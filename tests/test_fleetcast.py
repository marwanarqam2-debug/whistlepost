"""Fleet forecast: verdicts, shortfalls, publishing and drift."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import fleetcast, maintenance, stock
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

FROM = date(2024, 6, 1)
BEFORE = date(2024, 5, 1)


def seed_fleet(store: Store) -> None:
    """Three locomotives and four vehicles with staggered papers."""
    stock.add_locomotive(
        store,
        ACTOR,
        number="5521",
        kind="steam",
        wheel_arrangement="2-6-2",
        weight_kg=60000,
        max_trailing_kg=300000,
        max_speed_kmh=40,
        tractive_effort_deci_kn=900,
        exam_due=date(2025, 1, 1),
        boiler_cert_expires=date(2024, 6, 17),
    )
    stock.set_locomotive_status(store, ACTOR, "5521", "operational", on=BEFORE)
    stock.add_locomotive(
        store,
        ACTOR,
        number="D101",
        kind="diesel",
        wheel_arrangement="B",
        weight_kg=45000,
        max_trailing_kg=250000,
        max_speed_kmh=40,
        tractive_effort_deci_kn=700,
        exam_due=date(2024, 6, 10),
    )
    stock.set_locomotive_status(store, ACTOR, "D101", "operational", on=BEFORE)
    maintenance.report_defect(
        store,
        ACTOR,
        title="worn tyre profile",
        severity="major",
        locomotive="D101",
        reported_on=BEFORE,
    )
    stock.add_locomotive(
        store,
        ACTOR,
        number="9999",
        kind="steam",
        wheel_arrangement="0-6-0",
        weight_kg=50000,
        max_trailing_kg=200000,
        max_speed_kmh=25,
        tractive_effort_deci_kn=600,
        exam_due=date(2025, 6, 1),
        boiler_cert_expires=date(2025, 6, 1),
    )
    for number, seats, exam in (
        ("C1", 64, date(2025, 1, 1)),
        ("C2", 64, date(2024, 6, 20)),
        ("C3", 48, date(2025, 1, 1)),
    ):
        stock.add_vehicle(
            store,
            ACTOR,
            number=number,
            kind="carriage",
            weight_kg=30000,
            length_m=17,
            brake_type="vacuum",
            exam_due=exam,
            seats=seats,
        )
        stock.set_vehicle_status(store, ACTOR, number, "operational", on=BEFORE)
    stock.set_vehicle_status(store, ACTOR, "C3", "maintenance", on=BEFORE)
    stock.add_vehicle(
        store,
        ACTOR,
        number="BV1",
        kind="brake_van",
        weight_kg=20000,
        length_m=10,
        brake_type="vacuum",
        exam_due=date(2025, 1, 1),
    )
    maintenance.create_job(
        store,
        ACTOR,
        title="body overhaul",
        kind="overhaul",
        scheduled_on=date(2024, 6, 23),
        vehicle="C1",
    )


def make(store: Store, **kw: object) -> dict:
    args: dict = {
        "from_date": FROM,
        "weeks": 4,
        "required_locomotives": 1,
        "required_carriages": 2,
    }
    args.update(kw)
    return fleetcast.create_forecast(store, ACTOR, **args)  # type: ignore[arg-type]


def verdicts(view: dict, number: str) -> list[str]:
    return [line["verdict"] for line in view["lines"] if line["asset_number"] == number]


def test_verdicts_follow_papers_defects_and_jobs(store: Store) -> None:
    seed_fleet(store)
    view = make(store)
    assert view["code"] == "FC0001"
    assert view["status"] == "draft"
    assert view["to_date"] == "2024-06-28"
    # Boiler certificate expires inside week three.
    assert verdicts(view, "5521") == [
        "available",
        "available",
        "at_risk",
        "unavailable",
    ]
    # Major defect holds it at risk, then the exam expires.
    assert verdicts(view, "D101") == [
        "at_risk",
        "at_risk",
        "unavailable",
        "unavailable",
    ]
    # Stored stock is never promised.
    assert verdicts(view, "9999") == ["at_risk"] * 4
    assert verdicts(view, "C2") == [
        "available",
        "available",
        "at_risk",
        "unavailable",
    ]
    assert verdicts(view, "C3") == ["unavailable"] * 4
    # The overhaul job takes C1 out in week four only.
    assert verdicts(view, "C1") == [
        "available",
        "available",
        "available",
        "unavailable",
    ]
    reasons = [
        line["reasons"]
        for line in view["lines"]
        if line["asset_number"] == "5521" and line["week_start"] == "2024-06-15"
    ][0]
    assert any("boiler certificate expires 2024-06-17" in r for r in reasons)


def test_shortfall_weeks_are_counted(store: Store) -> None:
    seed_fleet(store)
    view = make(store)
    assert view["short_weeks"] == ["2024-06-15", "2024-06-22"]
    week_three = view["summary"][2]
    assert week_three["locomotives"] == {
        "available": 0,
        "at_risk": 2,
        "unavailable": 1,
    }
    assert week_three["locomotive_shortfall"] == 1
    assert week_three["carriage_shortfall"] == 1
    # The brake van is forecast but never counts as a carriage.
    assert week_three["carriages"]["available"] == 1


def test_create_validation(store: Store) -> None:
    with pytest.raises(ConflictError, match="empty"):
        make(store)
    seed_fleet(store)
    with pytest.raises(ValidationError):
        make(store, weeks=27)
    with pytest.raises(ValidationError, match="no requirement"):
        make(store, required_locomotives=0, required_carriages=0)
    with pytest.raises(ValidationError, match="actor"):
        fleetcast.create_forecast(
            store,
            None,
            from_date=FROM,
            weeks=4,
            required_locomotives=1,
            required_carriages=2,
        )


def test_publish_supersedes_same_horizon(store: Store) -> None:
    seed_fleet(store)
    first = make(store)
    fleetcast.set_forecast_status(store, ACTOR, first["code"], "published")
    second = make(store, notes="after the exam was booked")
    published = fleetcast.set_forecast_status(store, ACTOR, second["code"], "published")
    assert published["published_at"] is not None
    assert fleetcast.show_forecast(store, first["code"])["status"] == "superseded"
    assert [f["code"] for f in fleetcast.list_forecasts(store, status="published")] == [
        second["code"]
    ]
    with pytest.raises(Exception, match="already|can go"):
        fleetcast.set_forecast_status(store, ACTOR, second["code"], "published")
    draft = make(store, from_date=date(2024, 7, 1))
    discarded = fleetcast.set_forecast_status(store, ACTOR, draft["code"], "discarded")
    assert discarded["status"] == "discarded"
    with pytest.raises(NotFoundError):
        fleetcast.show_forecast(store, "FC9999")


def test_compare_names_drift(store: Store) -> None:
    seed_fleet(store)
    before = make(store)
    # The diesel gets a fresh exam and its defect is resolved.
    stock.renew_locomotive_papers(store, ACTOR, "D101", exam_due=date(2025, 6, 10))
    defect = maintenance.list_defects(store)[0]
    maintenance.set_defect_status(
        store, ACTOR, defect["id"], "resolved", resolution="tyre turned", on=BEFORE
    )
    after = make(store)
    drift = fleetcast.compare_forecasts(store, before["code"], after["code"])
    assert drift["improved"] == 4
    assert drift["worsened"] == 0
    assert {c["asset_number"] for c in drift["changes"]} == {"D101"}
    assert drift["changes"][0]["from"] == "at_risk"
    assert drift["changes"][0]["to"] == "available"
    assert drift["assets_joined"] == []
    assert drift["short_weeks_after"] == ["2024-06-15", "2024-06-22"]
    with pytest.raises(ValidationError, match="itself"):
        fleetcast.compare_forecasts(store, before["code"], before["code"])
    other = make(store, weeks=2)
    with pytest.raises(ConflictError, match="different horizons"):
        fleetcast.compare_forecasts(store, before["code"], other["code"])


def test_report_needs_a_published_forecast(store: Store) -> None:
    seed_fleet(store)
    with pytest.raises(NotFoundError, match="no published"):
        fleetcast.fleetcast_report(store, on=date(2024, 6, 16))
    view = make(store)
    fleetcast.set_forecast_status(store, ACTOR, view["code"], "published")
    report = fleetcast.fleetcast_report(store, on=date(2024, 6, 16))
    assert report["forecast"] == view["code"]
    assert report["current_week"]["week_start"] == "2024-06-15"
    assert report["current_week"]["short"] is True
    assert report["short_week_count"] == 2
