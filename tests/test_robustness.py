"""Timetable robustness: slack, turnrounds, crossings, absorption.

The conftest line is ALP (0m) -S1 6400m at 40km/h- BEX (6400m)
-S2 5500m at 25km/h- CIN (11800m), both sections single line,
and the ready passenger locomotive is good for 60km/h, so the
minimum running times are exact: S1 9.6min, S2 13.2min,
ALP-CIN 22.8min.
"""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR
from test_trains import plan, ready_passenger

from whistlepost import actuals, line, robustness, trains
from whistlepost.errors import NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)
FROM = date(2024, 6, 1)
TO = date(2024, 6, 30)


def test_slack_against_minimum_running_time(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store, "2A01")  # ALP->CIN 09:00-09:35, 35min booked
    plan(
        line_store,
        "2A02",
        from_station="CIN",
        to_station="BEX",
        depart_min=600,
        arrive_min=620,
    )  # 20min booked over S2 alone
    report = robustness.robustness_report(line_store, from_date=FROM, to_date=TO)
    assert report["services"] == 2
    assert report["days"] == 1
    first, second = report["rows"]
    assert first["sections"] == ["S1", "S2"]
    assert first["single_line_sections"] == ["S1", "S2"]
    assert first["distance_m"] == 11800
    assert first["scheduled_minutes"] == 35
    assert first["minimum_minutes"] == 22.8
    assert first["slack_minutes"] == 12.2
    assert first["slack_percent"] == 34.9  # 12.2 of the 35 booked
    assert first["route_complete"] is True
    assert first["flags"] == []
    assert second["sections"] == ["S2"]
    assert second["minimum_minutes"] == 13.2
    assert second["slack_minutes"] == 6.8
    assert second["slack_percent"] == 34.0
    assert report["average_slack_minutes"] == 9.5
    assert report["minimum_slack_minutes"] == 6.8
    assert report["tight_slack"] == []
    # Opposing, but the same formation turning round: no crossing.
    assert report["crossing_pairs"] == 0
    assert report["by_day"] == [
        {
            "service_date": "2024-06-06",
            "services": 2,
            "average_slack_minutes": 9.5,
            "minimum_slack_minutes": 6.8,
            "tight_slack": 0,
            "tight_turnarounds": 0,
            "tight_crossings": 0,
            "services_with_actuals": 0,
            "average_arrive_delay_minutes": None,
        }
    ]
    # A 7-minute slack floor flags the second service only.
    stricter = robustness.robustness_report(
        line_store, from_date=FROM, to_date=TO, min_slack_minutes=7
    )
    assert [row["service"] for row in stricter["tight_slack"]] == ["2A02"]


def test_turnaround_margin_and_displaced_formation(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store, "2A01", depart_min=600, arrive_min=635)
    # The set finishes at CIN but its next train starts at ALP,
    # ten minutes later: tight, and it starts somewhere else.
    plan(line_store, "2A02", depart_min=645, arrive_min=680)
    report = robustness.robustness_report(line_store, from_date=FROM, to_date=TO)
    first, second = report["rows"]
    assert first["next_service"] == "2A02"
    assert first["turnaround_minutes"] == 10
    assert first["turnaround_same_station"] is False
    assert first["flags"] == ["tight_turnaround", "formation_starts_elsewhere"]
    assert second["next_service"] is None
    assert second["turnaround_minutes"] is None
    assert report["turnarounds"] == 1
    assert report["average_turnaround_minutes"] == 10.0
    assert report["minimum_turnaround_minutes"] == 10
    assert report["tight_turnarounds"] == [
        {
            "service": "2A01",
            "service_date": "2024-06-06",
            "next_service": "2A02",
            "formation": "SET-A",
            "turnaround_minutes": 10,
            "same_station": False,
        }
    ]
    # Exactly at the floor is not tight.
    relaxed = robustness.robustness_report(
        line_store, from_date=FROM, to_date=TO, min_turnaround_minutes=10
    )
    assert relaxed["tight_turnarounds"] == []
    assert relaxed["rows"][0]["flags"] == ["formation_starts_elsewhere"]


def test_single_line_crossing_tightness(line_store: Store) -> None:
    ready_passenger(line_store)
    ready_passenger(line_store, code="SET-B", loco="7803")
    plan(line_store, "2A01", depart_min=600, arrive_min=635)
    plan(
        line_store,
        "2A02",
        formation_ref="SET-B",
        from_station="CIN",
        to_station="ALP",
        depart_min=638,
        arrive_min=673,
    )
    report = robustness.robustness_report(line_store, from_date=FROM, to_date=TO)
    assert report["crossing_pairs"] == 1
    crossing = report["crossings"][0]
    assert crossing["services"] == ["2A01", "2A02"]
    assert crossing["formations"] == ["SET-A", "SET-B"]
    assert crossing["shared_single_line_sections"] == ["S1", "S2"]
    # Estimated occupancy by length: 2A01 clears S2 at 10:35 and
    # 2A02 enters it at 10:38, a 3-minute separation; on S1 the
    # gap is 35.4 minutes.  The tightest section decides.
    assert crossing["separations"] == [
        {"section": "S2", "separation_minutes": 3.0},
        {"section": "S1", "separation_minutes": 35.4},
    ]
    assert crossing["tightest_section"] == "S2"
    assert crossing["separation_minutes"] == 3.0
    assert crossing["tight"] is True
    assert report["tight_crossing_count"] == 1
    for row in report["rows"]:
        assert row["crossing_count"] == 1
        assert row["min_crossing_separation_minutes"] == 3.0
        assert row["flags"] == ["tight_crossing"]
    # Exactly at the floor is not tight.
    relaxed = robustness.robustness_report(
        line_store, from_date=FROM, to_date=TO, min_crossing_minutes=3
    )
    assert relaxed["tight_crossing_count"] == 0
    assert relaxed["rows"][0]["flags"] == []


def test_delay_absorption_from_actuals(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store, "2A01")  # 09:00-09:35
    plan(
        line_store,
        "2A02",
        from_station="CIN",
        to_station="ALP",
        depart_min=600,
        arrive_min=635,
    )
    for code in ("2A01", "2A02"):
        trains.set_service_status(line_store, ACTOR, code, "confirmed", on=ON)
    # Ten late away, five late in: half the lateness absorbed.
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_depart_min=550,
        actual_arrive_min=580,
    )
    # Away on time, three late in: time lost on the road.
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A02",
        on=ON,
        actual_depart_min=600,
        actual_arrive_min=638,
    )
    report = robustness.robustness_report(line_store, from_date=FROM, to_date=TO)
    first, second = report["rows"]
    assert first["actual"] == {
        "outcome": "ran",
        "actual_depart": "09:10",
        "actual_arrive": "09:40",
        "actual_minutes": 30,
        "depart_delay_minutes": 10,
        "arrive_delay_minutes": 5,
        "absorbed_minutes": 5,
        "absorption_percent": 50.0,
    }
    assert second["actual"]["absorbed_minutes"] == -3
    assert second["actual"]["absorption_percent"] is None
    assert report["absorption"] == {
        "services_with_actuals": 2,
        "ran_with_actuals": 2,
        "late_departures": 1,
        "average_depart_delay_minutes": 5.0,
        "average_arrive_delay_minutes": 4.0,
        "total_absorbed_minutes": 2,
        "fully_recovered": 0,
        "lost_more_time": 1,
    }
    assert report["by_day"][0]["average_arrive_delay_minutes"] == 4.0


def test_restricted_section_eats_the_slack(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store, "2A01")  # 09:00-09:35
    line.set_section_status(line_store, ACTOR, "S2", "restricted")
    detail = robustness.service_robustness(line_store, "2A01", on=ON)
    # S2 capped at 15km/h: 22.0min minimum there, 31.6 in all,
    # leaving 3.4min of the 35 booked.
    assert detail["minimum_minutes"] == 31.6
    assert detail["slack_minutes"] == 3.4
    assert detail["slack_percent"] == 9.7
    assert detail["flags"] == ["tight_slack"]
    assert detail["section_detail"] == [
        {
            "section": "S1",
            "track": "single",
            "status": "open",
            "length_m": 6400,
            "speed_limit_kmh": 40,
            "effective_speed_kmh": 40,
            "minimum_minutes": 9.6,
            "estimated_entry": "09:00",
            "estimated_exit": "09:19",
            "estimated_entry_min": 540.0,
            "estimated_exit_min": 558.8,
        },
        {
            "section": "S2",
            "track": "single",
            "status": "restricted",
            "length_m": 5500,
            "speed_limit_kmh": 25,
            "effective_speed_kmh": 15,
            "minimum_minutes": 22.0,
            "estimated_entry": "09:19",
            "estimated_exit": "09:35",
            "estimated_entry_min": 558.8,
            "estimated_exit_min": 575.0,
        },
    ]
    assert detail["crossings"] == []
    assert detail["actual"] is None


def test_window_thresholds_empty_and_cancelled(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store, "2A01")
    with pytest.raises(ValidationError, match="before it starts"):
        robustness.robustness_report(line_store, from_date=TO, to_date=FROM)
    with pytest.raises(ValidationError, match="minimum slack minutes"):
        robustness.robustness_report(
            line_store, from_date=FROM, to_date=TO, min_slack_minutes=-1
        )
    with pytest.raises(NotFoundError, match="no such service"):
        robustness.service_robustness(line_store, "9Z99", on=ON)
    # Nothing runs in July.
    empty = robustness.robustness_report(
        line_store, from_date=date(2024, 7, 1), to_date=date(2024, 7, 31)
    )
    assert empty["services"] == 0
    assert empty["average_slack_minutes"] is None
    assert empty["minimum_slack_minutes"] is None
    assert empty["rows"] == []
    assert empty["by_day"] == []
    assert empty["absorption"]["services_with_actuals"] == 0
    assert empty["absorption"]["average_arrive_delay_minutes"] is None
    # A cancelled service leaves the timetable being judged.
    trains.set_service_status(line_store, ACTOR, "2A01", "cancelled", on=ON)
    report = robustness.robustness_report(line_store, from_date=FROM, to_date=TO)
    assert report["services"] == 0
    with pytest.raises(ValidationError, match="cancelled"):
        robustness.service_robustness(line_store, "2A01", on=ON)
