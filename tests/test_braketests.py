"""Brake tests: derived verdicts, restrictions and the shed report."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import braketests, crew, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)


def world(store: Store) -> None:
    crew.add_person(
        store, ACTOR, code="GUARD", name="Gwen Guard", joined_on=date(2020, 1, 1)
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
    for number in ("C101", "C102"):
        stock.add_vehicle(
            store,
            ACTOR,
            number=number,
            kind="carriage",
            weight_kg=30_000,
            length_m=19,
            brake_type="vacuum",
            exam_due=date(2025, 1, 1),
            seats=48,
            home_station="ALP",
        )


def continuity(store: Store, **overrides: object) -> dict:
    args: dict = {
        "tester_ref": "GUARD",
        "kind": "continuity",
        "vehicles_count": 2,
        "created_deci": 220,
        "held_deci": 215,
        "held_minutes": 5,
        "on": ON,
    }
    args.update(overrides)
    return braketests.record_test(store, ACTOR, "7802", **args)


def test_passing_continuity_is_derived_not_declared(line_store: Store) -> None:
    world(line_store)
    view = continuity(line_store)
    assert view["code"] == "BRT0001"
    assert view["result"] == "pass"
    assert view["created_inhg"] == 22.0
    assert view["leakage_inhg_per_minute"] == 0.1
    assert view["failure_reasons"] == []
    assert view["restriction"] is None


def test_low_vacuum_and_leak_fail_and_restrict(line_store: Store) -> None:
    world(line_store)
    view = continuity(line_store, created_deci=205, held_deci=180, held_minutes=5)
    assert view["result"] == "fail"
    assert any("below the 21.0" in r for r in view["failure_reasons"])
    assert any("leaked 0.5" in r for r in view["failure_reasons"])
    assert view["restriction"] == "BRR0001"
    # A second failure keeps the same live restriction.
    again = continuity(line_store, created_deci=200, held_deci=200)
    assert again["restriction"] == "BRR0001"
    assert len(braketests.list_restrictions(line_store, status="active")) == 1


def test_only_a_passing_full_test_lifts_the_restriction(
    line_store: Store,
) -> None:
    world(line_store)
    continuity(line_store, created_deci=200, held_deci=200)
    # A continuity pass proves the pipe, not the train: still held.
    view = continuity(line_store)
    assert view["result"] == "pass"
    assert view["restriction"] == "BRR0001"
    full = braketests.record_test(
        line_store,
        ACTOR,
        "7802",
        tester_ref="GUARD",
        kind="full",
        vehicles_count=2,
        created_deci=225,
        held_deci=220,
        held_minutes=5,
        vehicle_checks=[
            {
                "vehicle": "C101",
                "piston_travel_mm": 120,
                "cylinder_ok": True,
                "handbrake_ok": True,
            },
            {
                "vehicle": "C102",
                "piston_travel_mm": 140,
                "cylinder_ok": True,
                "handbrake_ok": True,
            },
        ],
        on=ON,
    )
    assert full["result"] == "pass"
    assert full["restriction"] is None
    lifted = braketests.list_restrictions(line_store, status="lifted")
    assert lifted[0]["lifted_by_test"] == full["code"]
    assert [v["vehicle"] for v in full["vehicles"]] == ["C101", "C102"]


def test_vehicle_defects_fail_a_full_test(line_store: Store) -> None:
    world(line_store)
    view = braketests.record_test(
        line_store,
        ACTOR,
        "7802",
        tester_ref="GUARD",
        kind="full",
        vehicles_count=2,
        created_deci=225,
        held_deci=224,
        held_minutes=5,
        vehicle_checks=[
            {
                "vehicle": "C101",
                "piston_travel_mm": 210,
                "cylinder_ok": False,
                "handbrake_ok": True,
            },
            {
                "vehicle": "C102",
                "piston_travel_mm": 100,
                "cylinder_ok": True,
                "handbrake_ok": False,
            },
        ],
        on=ON,
    )
    assert view["result"] == "fail"
    reasons = " ".join(view["failure_reasons"])
    assert "C101 brake cylinder" in reasons
    assert "piston travel 210mm" in reasons
    assert "C102 handbrake" in reasons


def test_full_test_needs_every_vehicle_once(line_store: Store) -> None:
    world(line_store)
    with pytest.raises(ValidationError, match="names every vehicle"):
        braketests.record_test(
            line_store,
            ACTOR,
            "7802",
            tester_ref="GUARD",
            kind="full",
            vehicles_count=2,
            created_deci=225,
            held_deci=220,
            held_minutes=5,
            on=ON,
        )
    check = {
        "vehicle": "C101",
        "piston_travel_mm": 100,
        "cylinder_ok": True,
        "handbrake_ok": True,
    }
    with pytest.raises(ConflictError, match="checked twice"):
        braketests.record_test(
            line_store,
            ACTOR,
            "7802",
            tester_ref="GUARD",
            kind="full",
            vehicles_count=2,
            created_deci=225,
            held_deci=220,
            held_minutes=5,
            vehicle_checks=[check, dict(check)],
            on=ON,
        )
    with pytest.raises(ValidationError, match="every vehicle"):
        continuity(line_store, vehicle_checks=[check])


def test_held_vacuum_cannot_exceed_created(line_store: Store) -> None:
    world(line_store)
    with pytest.raises(ValidationError, match="only loses vacuum"):
        continuity(line_store, created_deci=210, held_deci=220)


def test_leakage_kind_has_a_tighter_limit(line_store: Store) -> None:
    world(line_store)
    # 0.3 inHg/min passes continuity but fails the leakage limit.
    view = continuity(
        line_store, kind="leakage", created_deci=215, held_deci=200, held_minutes=5
    )
    assert view["result"] == "fail"
    assert any("above the 0.2" in r for r in view["failure_reasons"])


def test_report_restricted_stale_and_pass_rate(line_store: Store) -> None:
    world(line_store)
    continuity(line_store)  # 7802 passes on ON
    braketests.record_test(
        line_store,
        ACTOR,
        "D101",
        tester_ref="GUARD",
        kind="continuity",
        vehicles_count=0,
        created_deci=190,
        held_deci=190,
        held_minutes=5,
        on=ON,
    )
    report = braketests.braketest_report(line_store, on=ON)
    assert report["locomotives"] == 2
    assert [r["locomotive"] for r in report["restricted"]] == ["D101"]
    assert report["stale_passes"] == ["D101"]
    assert report["awaiting_retest"] == ["D101"]
    assert report["tests_in_window"] == 2
    assert report["pass_rate_percent"] == 50.0
    # Four weeks on, even the passing locomotive's proof is stale.
    later = braketests.braketest_report(line_store, on=date(2024, 6, 29))
    assert later["stale_passes"] == ["7802", "D101"]
    assert later["pass_rate_percent"] is None
