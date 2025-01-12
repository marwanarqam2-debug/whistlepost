from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, footplate, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 1)
DAY = date(2026, 7, 4)


def setup_railway(store: Store) -> None:
    stock.add_locomotive(
        store,
        ACTOR,
        number="7802",
        kind="steam",
        wheel_arrangement="2-6-0",
        weight_kg=52000,
        max_trailing_kg=240000,
        max_speed_kmh=60,
        tractive_effort_deci_kn=850,
        boiler_cert_expires=date(2027, 3, 31),
        exam_due=date(2026, 12, 1),
        home_station="ALP",
    )
    stock.set_locomotive_status(store, ACTOR, "7802", "operational", on=ON)
    stock.add_locomotive(
        store,
        ACTOR,
        number="D1",
        kind="diesel",
        wheel_arrangement="B",
        weight_kg=30000,
        max_trailing_kg=150000,
        max_speed_kmh=40,
        tractive_effort_deci_kn=400,
        exam_due=date(2026, 12, 1),
        home_station="ALP",
    )
    stock.set_locomotive_status(store, ACTOR, "D1", "operational", on=ON)
    crew.add_person(store, ACTOR, code="DR01", name="Dee Driver")
    crew.grant_competency(
        store,
        ACTOR,
        "DR01",
        role="driver",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2027, 1, 1),
    )
    crew.add_person(store, ACTOR, code="FM01", name="Fred Fireman")
    crew.grant_competency(
        store,
        ACTOR,
        "FM01",
        role="fireman",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2026, 7, 3),
    )


def book(store: Store, **kw: object) -> dict:
    args: dict = {
        "kind": "steam_driver",
        "locomotive_ref": "7802",
        "instructor_ref": "DR01",
        "participant_name": "Pat Guest",
        "participant_age": 40,
        "session_on": DAY,
        "start_min": 600,
        "end_min": 720,
        "price_cents": 40000,
        "station_ref": "ALP",
        "on": ON,
    }
    args.update(kw)
    return footplate.book(store, ACTOR, **args)  # type: ignore[arg-type]


def test_booking_rules(line_store: Store) -> None:
    setup_railway(line_store)
    view = book(line_store)
    assert view["code"] == "FXP0001"
    assert view["deposit_due_cents"] == 10000
    assert view["minutes"] == 120
    with pytest.raises(ValidationError, match="at least 18"):
        book(line_store, participant_age=17, start_min=780, end_min=840)
    with pytest.raises(ConflictError, match="needs a steam"):
        book(line_store, locomotive_ref="D1", start_min=780, end_min=840)
    with pytest.raises(ConflictError, match="already has session"):
        book(line_store, participant_name="Other", start_min=660, end_min=780)
    with pytest.raises(ConflictError, match="expired"):
        # FM01's fireman ticket runs out the day before.
        book(
            line_store,
            kind="steam_fireman",
            instructor_ref="FM01",
            participant_age=20,
            start_min=780,
            end_min=840,
        )
    with pytest.raises(ValidationError, match="past"):
        book(line_store, session_on=date(2026, 5, 1))


def test_payment_confirm_complete(line_store: Store) -> None:
    setup_railway(line_store)
    book(line_store)
    with pytest.raises(ConflictError, match="deposit"):
        footplate.confirm(line_store, ACTOR, "FXP0001", on=ON)
    footplate.pay(line_store, ACTOR, "FXP0001", amount_cents=10000, on=ON)
    view = footplate.confirm(line_store, ACTOR, "FXP0001", on=ON)
    assert view["status"] == "confirmed"
    with pytest.raises(ConflictError, match="overpays"):
        footplate.pay(line_store, ACTOR, "FXP0001", amount_cents=30001, on=ON)
    with pytest.raises(ConflictError, match="not run yet"):
        footplate.complete(line_store, ACTOR, "FXP0001", briefing_signed=True, on=ON)
    footplate.pay(line_store, ACTOR, "FXP0001", amount_cents=30000, on=ON)
    with pytest.raises(ConflictError, match="briefing"):
        footplate.complete(line_store, ACTOR, "FXP0001", on=DAY)
    view = footplate.complete(
        line_store, ACTOR, "FXP0001", trips=3, briefing_signed=True, on=DAY
    )
    assert view["status"] == "completed" and view["trips"] == 3
    report = footplate.report(line_store, on=DAY)
    assert report["taken_cents"] == 40000
    assert report["completed_trips"] == 3


def test_cancel_refund_by_notice(line_store: Store) -> None:
    setup_railway(line_store)
    book(line_store)
    footplate.pay(line_store, ACTOR, "FXP0001", amount_cents=40000, on=ON)
    view = footplate.cancel(
        line_store, ACTOR, "FXP0001", reason="ill", on=date(2026, 6, 25)
    )  # 9 days' notice
    assert view["refund_cents"] == 20000
    book(line_store, participant_name="Late", session_on=date(2026, 7, 5))
    footplate.pay(line_store, ACTOR, "FXP0002", amount_cents=40000, on=ON)
    view = footplate.cancel(
        line_store, ACTOR, "FXP0002", reason="ill", on=date(2026, 7, 1)
    )  # 4 days
    assert view["refund_cents"] == 0


def test_reschedule_and_due(line_store: Store) -> None:
    setup_railway(line_store)
    book(line_store)
    due = footplate.due_list(line_store, on=date(2026, 6, 30))
    assert due["deposit_outstanding"][0]["code"] == "FXP0001"
    assert due["unconfirmed_within_week"] == ["FXP0001"]
    view = footplate.reschedule(
        line_store, ACTOR, "FXP0001", session_on=date(2026, 8, 1), on=ON
    )
    assert view["session_on"] == "2026-08-01"
    with pytest.raises(ValidationError, match="past"):
        footplate.reschedule(
            line_store, ACTOR, "FXP0001", session_on=date(2026, 5, 1), on=ON
        )
    rows = footplate.list_sessions(line_store, status="booked", on=ON)
    assert [r["code"] for r in rows] == ["FXP0001"]
    with pytest.raises(ValidationError):
        footplate.list_sessions(line_store, status="maybe", on=ON)


def test_no_show_diesel_and_actor(line_store: Store) -> None:
    setup_railway(line_store)
    with pytest.raises(ValidationError, match="actor"):
        footplate.book(
            line_store,
            None,
            kind="diesel_cab",
            locomotive_ref="D1",
            instructor_ref="DR01",
            participant_name="Kid Guest",
            participant_age=12,
            session_on=DAY,
            start_min=600,
            end_min=660,
            price_cents=15000,
            on=ON,
        )
    view = book(
        line_store,
        kind="diesel_cab",
        locomotive_ref="D1",
        participant_name="Kid Guest",
        participant_age=12,
        end_min=660,
        price_cents=15000,
    )
    assert view["kind"] == "diesel_cab"
    assert view["deposit_due_cents"] == 3750
    with pytest.raises(ConflictError, match="not run yet"):
        footplate.no_show(line_store, ACTOR, view["code"], on=ON)
    footplate.pay(line_store, ACTOR, view["code"], amount_cents=3750, on=ON)
    view = footplate.no_show(line_store, ACTOR, view["code"], on=DAY)
    assert view["status"] == "no_show" and view["refund_cents"] == 0
    with pytest.raises(ConflictError, match="no_show"):
        footplate.pay(line_store, ACTOR, view["code"], amount_cents=1, on=DAY)


def test_full_refund_with_long_notice(line_store: Store) -> None:
    setup_railway(line_store)
    book(line_store)
    footplate.pay(line_store, ACTOR, "FXP0001", amount_cents=40000, on=ON)
    # 33 days' notice: everything paid comes back.
    view = footplate.cancel(line_store, ACTOR, "FXP0001", reason="changed plans", on=ON)
    assert view["refund_cents"] == 40000
    assert view["notice_days"] == 33
    report = footplate.report(line_store, on=ON)
    assert report["refunded_cents"] == 40000
    assert report["outstanding_cents"] == 0
