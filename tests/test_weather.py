from datetime import date

import pytest
from conftest import ACTOR
from test_crew import plan_train
from test_trains import ON, ready_passenger

from whistlepost import trains, weather
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store


def observe_fog(store: Store, visibility: int = 120) -> dict:
    return weather.record_observation(
        store,
        ACTOR,
        condition="fog",
        observed_on=ON,
        observed_min=7 * 60,
        section="S1",
        visibility_m=visibility,
        notes="Signals barely sighted from ALP box",
    )


def impose_fog(store: Store, **kw: object) -> dict:
    args: dict = {
        "starts_on": ON,
        "starts_min": 7 * 60,
        "ends_on": ON,
        "ends_min": 12 * 60,
        "observation": "WX0001",
    }
    args.update(kw)
    return weather.impose_restriction(store, ACTOR, **args)  # type: ignore[arg-type]


def test_observation_rules_and_recommendation(line_store: Store) -> None:
    with pytest.raises(ValidationError, match="visibility"):
        weather.record_observation(
            line_store,
            ACTOR,
            condition="fog",
            observed_on=ON,
            observed_min=420,
            section="S1",
        )
    with pytest.raises(ValidationError, match="station or on a section"):
        weather.record_observation(
            line_store,
            ACTOR,
            condition="clear",
            observed_on=ON,
            observed_min=420,
            station="ALP",
            section="S1",
        )
    view = observe_fog(line_store)
    assert view["code"] == "WX0001"
    assert view["where"] == "S1" and view["at_station"] is False
    assert view["recommendation"]["action"] == "speed"
    assert view["recommendation"]["max_speed_kmh"] == 15
    # The recommendation table across conditions.
    assert weather.recommendation("fog", visibility_m=30)["action"] == "closure"
    assert weather.recommendation("fog", visibility_m=900)["action"] == "none"
    assert weather.recommendation("high_wind", wind_kmh=80)["max_speed_kmh"] == 20
    assert weather.recommendation("heat", temperature_c_x10=390)["max_speed_kmh"] == 20
    assert weather.recommendation("ice", temperature_c_x10=-20)["max_speed_kmh"] == 30
    assert weather.recommendation("flood", rainfall_mm_x10=450)["action"] == "closure"
    assert weather.recommendation("leaf_fall")["max_speed_kmh"] == 25
    assert weather.recommendation("lightning")["action"] == "closure"
    assert weather.recommendation("clear")["action"] == "none"
    listed = weather.list_observations(line_store, condition="fog", on=ON)
    assert [o["code"] for o in listed] == ["WX0001"]


def test_impose_from_observation_and_redundancy(line_store: Store) -> None:
    observe_fog(line_store)
    view = impose_fog(line_store)
    assert view["code"] == "WR0001"
    assert view["section"] == "S1" and view["cause"] == "fog"
    assert view["kind"] == "speed" and view["max_speed_kmh"] == 15
    assert view["observation"] == "WX0001"
    # A looser overlapping cap is redundant while the fog cap stands.
    with pytest.raises(ConflictError, match="already restricted by WR0001"):
        weather.impose_restriction(
            line_store,
            ACTOR,
            section="S1",
            cause="leaf_fall",
            max_speed_kmh=25,
            starts_on=ON,
            starts_min=8 * 60,
            ends_on=ON,
            ends_min=10 * 60,
            reason="leaves",
        )
    # A stricter closure may overlay it and governs until lifted.
    closure = weather.impose_restriction(
        line_store,
        ACTOR,
        section="S1",
        cause="flood",
        kind="closure",
        starts_on=ON,
        starts_min=9 * 60,
        ends_on=ON,
        ends_min=10 * 60,
        reason="water over ballast",
    )
    assert (
        weather.speed_cap(
            line_store, 1, on=ON, depart_min=9 * 60 + 30, arrive_min=10 * 60
        )
        == 0
    )
    weather.lift_restriction(
        line_store,
        ACTOR,
        closure["code"],
        on=ON,
        minute=9 * 60 + 45,
        reason="water receded",
    )
    # Lifting the closure falls back to the fog cap, not to clear.
    assert (
        weather.speed_cap(
            line_store, 1, on=ON, depart_min=9 * 60 + 30, arrive_min=10 * 60
        )
        == 15
    )
    # A cap at or above the section limit restricts nothing.
    with pytest.raises(ValidationError, match="not below"):
        weather.impose_restriction(
            line_store,
            ACTOR,
            section="S2",
            cause="heat",
            max_speed_kmh=25,
            starts_on=ON,
            starts_min=0,
            ends_on=ON,
            ends_min=60,
            reason="hot",
        )


def test_restriction_lifecycle(line_store: Store) -> None:
    observe_fog(line_store)
    impose_fog(line_store)
    # Not started yet at 06:00: lift refuses, cancel is the verb.
    with pytest.raises(ConflictError, match="not started"):
        weather.lift_restriction(
            line_store, ACTOR, "WR0001", on=ON, minute=360, reason="clearing"
        )
    future = weather.impose_restriction(
        line_store,
        ACTOR,
        section="S2",
        cause="heat",
        max_speed_kmh=15,
        starts_on=date(2026, 6, 7),
        starts_min=600,
        ends_on=date(2026, 6, 7),
        ends_min=900,
        reason="forecast heat",
    )
    with pytest.raises(ConflictError, match="already in force"):
        weather.cancel_restriction(
            line_store, ACTOR, "WR0001", on=ON, minute=500, reason="changed mind"
        )
    cancelled = weather.cancel_restriction(
        line_store, ACTOR, future["code"], on=ON, minute=500, reason="forecast eased"
    )
    assert cancelled["status"] == "cancelled"
    # After its window the fog cap sweeps to expired, not lifted.
    with pytest.raises(ConflictError, match="already ended"):
        weather.lift_restriction(
            line_store, ACTOR, "WR0001", on=ON, minute=13 * 60, reason="late"
        )
    expired = weather.expire_restrictions(line_store, ACTOR, on=ON, minute=13 * 60)
    assert [r["code"] for r in expired] == ["WR0001"]
    assert expired[0]["status"] == "expired"
    assert weather.list_restrictions(line_store, status="imposed") == []
    assert len(weather.list_restrictions(line_store, on=ON)) == 1
    assert len(weather.list_restrictions(line_store, section="S2")) == 1


def test_affected_services_and_warnings(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store)  # 2A01 ALP->CIN 10:00-11:00 over S1 and S2
    observe_fog(line_store)
    impose_fog(line_store)
    affected = weather.affected_services(line_store, "WR0001")
    assert len(affected) == 1
    assert affected[0]["service"] == "2A01"
    assert affected[0]["cannot_run"] is False
    # 6.4km at 15km/h instead of 40: about 16 extra minutes.
    assert affected[0]["expected_delay_min"] == 16
    warnings = weather.service_warnings(line_store, "2A01", on=ON)
    assert warnings[0]["restriction"] == "WR0001"
    assert warnings[0]["expected_delay_min"] == 16
    view = weather.show_restriction(line_store, "WR0001")
    assert view["affected_services"][0]["service"] == "2A01"


def test_planning_and_confirmation_respect_weather(line_store: Store) -> None:
    ready_passenger(line_store)
    observe_fog(line_store)
    impose_fog(line_store)
    # 35 minutes was achievable at line speed; under a 15km/h fog cap
    # over S1 it is not, so planning refuses.
    with pytest.raises(FitnessError, match="minimum"):
        trains.plan_service(
            line_store,
            ACTOR,
            code="2A02",
            service_date=ON,
            formation_ref="SET-A",
            from_station="ALP",
            to_station="CIN",
            depart_min=8 * 60,
            arrive_min=8 * 60 + 35,
        )
    # A slower booking plans, then a closure blocks confirmation.
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A03",
        service_date=ON,
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=8 * 60,
        arrive_min=9 * 60 + 30,
    )
    weather.impose_restriction(
        line_store,
        ACTOR,
        section="S2",
        cause="flood",
        kind="closure",
        starts_on=ON,
        starts_min=8 * 60,
        ends_on=ON,
        ends_min=10 * 60,
        reason="washout",
    )
    with pytest.raises(FitnessError, match="closed by a weather restriction"):
        trains.set_service_status(line_store, ACTOR, "2A03", "confirmed", on=ON)
    warnings = weather.service_warnings(line_store, "2A03", on=ON)
    assert warnings[0]["cannot_run"] is True


def test_weather_report(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store)
    observe_fog(line_store)
    impose_fog(line_store)
    weather.record_observation(
        line_store,
        ACTOR,
        condition="heat",
        observed_on=ON,
        observed_min=13 * 60,
        station="ALP",
        temperature_c_x10=365,
    )
    report = weather.weather_report(line_store, from_date=ON, to_date=ON)
    assert report["restrictions"] == 1
    assert report["closures"] == 0
    assert report["restricted_section_hours"] == 5.0
    assert report["affected_services"] == 1
    assert report["restrictions_by_cause"] == [{"cause": "fog", "count": 1}]
    assert {o["condition"] for o in report["observations_by_condition"]} == {
        "fog",
        "heat",
    }
    with pytest.raises(ValidationError, match="before its start"):
        weather.weather_report(line_store, from_date=ON, to_date=date(2026, 6, 1))
