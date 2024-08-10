"""Boiler water: derived specification, actions and retest closure."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, stock, waterchem
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)


def world(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="FIT", name="Fred Fitter", joined_on=date(2020, 1, 1)
    )
    stock.add_locomotive(
        store,
        ACTOR,
        number="7802",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=70_000,
        max_trailing_kg=400_000,
        max_speed_kmh=60,
        tractive_effort_deci_kn=2000,
        exam_due=date(2025, 1, 1),
        boiler_cert_expires=date(2030, 1, 1),
        home_station="ALP",
    )
    stock.add_locomotive(
        store,
        ACTOR,
        number="D101",
        kind="diesel",
        wheel_arrangement="B",
        weight_kg=50_000,
        max_trailing_kg=300_000,
        max_speed_kmh=50,
        tractive_effort_deci_kn=1500,
        exam_due=date(2025, 1, 1),
        home_station="ALP",
    )


def sample(store: Store, loco: str = "7802", **overrides: object) -> dict:
    args: dict = {
        "sampled_by_ref": "FIT",
        "ph_tenths": 108,
        "alkalinity_tenths": 22000,
        "hardness_ppm": 4,
        "tds_ppm": 1800,
        "on": ON,
    }
    args.update(overrides)
    return waterchem.record_sample(store, ACTOR, loco, **args)


def test_in_spec_sample_opens_nothing(line_store: Store) -> None:
    world(line_store)
    view = sample(line_store)
    assert view["code"] == "WQS0001"
    assert view["in_spec"] is True
    assert view["ph"] == 10.8
    assert view["open_action"] is None


def test_out_of_spec_opens_an_action_with_reasons(line_store: Store) -> None:
    world(line_store)
    view = sample(line_store, ph_tenths=95, hardness_ppm=40, tds_ppm=4200)
    assert view["in_spec"] is False
    reasons = " ".join(view["breaches"])
    assert "pH 9.5 below 10.0" in reasons
    assert "hardness 40 ppm" in reasons
    assert "TDS 4200 ppm" in reasons
    assert view["open_action"] == "WQA0001"
    # A second bad sample keeps the same open action.
    again = sample(line_store, ph_tenths=96)
    assert again["open_action"] == "WQA0001"
    assert len(waterchem.list_actions(line_store, status="open")) == 1


def test_treatment_alone_does_not_close_only_retest_does(
    line_store: Store,
) -> None:
    world(line_store)
    sample(line_store, ph_tenths=95)
    action = waterchem.record_treatment(
        line_store,
        ACTOR,
        "WQA0001",
        kind="dose",
        person_ref="FIT",
        quantity_ml=500,
        on=ON,
    )
    assert action["status"] == "open"
    assert action["treatments"][0]["quantity_ml"] == 500
    waterchem.record_treatment(
        line_store, ACTOR, "WQA0001", kind="blowdown", person_ref="FIT", on=ON
    )
    view = sample(line_store)  # back in specification
    assert view["open_action"] is None
    closed = waterchem.list_actions(line_store, status="closed")
    assert closed[0]["closed_by_sample"] == view["code"]
    assert len(closed[0]["treatments"]) == 2
    with pytest.raises(ConflictError, match="open action"):
        waterchem.record_treatment(
            line_store,
            ACTOR,
            "WQA0001",
            kind="dose",
            person_ref="FIT",
            quantity_ml=100,
            on=ON,
        )


def test_dose_states_a_quantity(line_store: Store) -> None:
    world(line_store)
    sample(line_store, ph_tenths=95)
    with pytest.raises(ValidationError, match="how much"):
        waterchem.record_treatment(
            line_store, ACTOR, "WQA0001", kind="dose", person_ref="FIT", on=ON
        )


def test_diesel_has_no_boiler_water(line_store: Store) -> None:
    world(line_store)
    with pytest.raises(ConflictError, match="steam locomotives"):
        sample(line_store, loco="D101")


def test_report_open_actions_overdue_and_rate(line_store: Store) -> None:
    world(line_store)
    sample(line_store)  # in spec on ON
    sample(line_store, ph_tenths=95)  # out of spec, action opens
    report = waterchem.waterchem_report(line_store, on=ON)
    assert report["steam_locomotives"] == 1
    assert [a["locomotive"] for a in report["open_actions"]] == ["7802"]
    assert report["samples_overdue"] == []
    assert report["in_spec_rate_percent"] == 50.0
    later = waterchem.waterchem_report(line_store, on=date(2024, 7, 1))
    assert later["samples_overdue"] == ["7802"]
    assert later["in_spec_rate_percent"] is None
