from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, infrastructure, tours
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 1)
DAY = date(2026, 7, 4)


def setup_guides(store: Store) -> None:
    crew.add_person(store, ACTOR, code="FT01", name="Fay Fitter")
    crew.grant_competency(
        store,
        ACTOR,
        "FT01",
        role="fitter",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2027, 1, 1),
    )
    crew.add_person(store, ACTOR, code="SB01", name="Sue Signalman")
    crew.grant_competency(
        store,
        ACTOR,
        "SB01",
        role="signalman",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2026, 7, 3),
    )
    crew.add_person(store, ACTOR, code="SH01", name="Sid Shunter")
    crew.grant_competency(
        store,
        ACTOR,
        "SH01",
        role="shunter",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2027, 1, 1),
    )


def add_tour(store: Store, **kw: object) -> dict:
    args: dict = {
        "kind": "shed_tour",
        "guide_ref": "FT01",
        "station_ref": "ALP",
        "tour_on": DAY,
        "start_min": 600,
        "end_min": 690,
        "price_per_head_cents": 1500,
        "on": ON,
    }
    args.update(kw)
    return tours.add_tour(store, ACTOR, **args)  # type: ignore[arg-type]


def book(store: Store, tour: str = "TOUR0001", **kw: object) -> dict:
    args: dict = {
        "lead_name": "Pat Guest",
        "party_size": 4,
        "youngest_age": 30,
        "on": ON,
    }
    args.update(kw)
    return tours.book(store, ACTOR, tour, **args)  # type: ignore[arg-type]


def test_scheduling_rules(line_store: Store) -> None:
    setup_guides(line_store)
    view = add_tour(line_store)
    assert view["code"] == "TOUR0001"
    assert view["capacity"] == 12 and view["min_group"] == 4
    assert view["minutes"] == 90
    # The guide, and the shed at that station, are both taken then.
    with pytest.raises(ConflictError, match="guide already has tour"):
        add_tour(line_store, start_min=660, end_min=720)
    crew.add_person(line_store, ACTOR, code="FT02", name="Second Fitter")
    crew.grant_competency(
        line_store,
        ACTOR,
        "FT02",
        role="fitter",
        assessed_on=date(2026, 1, 1),
        expires_on=date(2027, 1, 1),
    )
    with pytest.raises(ConflictError, match="already runs from that station"):
        add_tour(line_store, guide_ref="FT02", start_min=660, end_min=720)
    # SB01's signalman ticket runs out the day before the tour.
    with pytest.raises(ConflictError, match="expired"):
        add_tour(
            line_store,
            kind="signal_box",
            guide_ref="SB01",
            start_min=780,
            end_min=840,
        )
    # A fitter may not lead a signal-box visit at all.
    with pytest.raises(ConflictError, match="holds no signalman"):
        add_tour(
            line_store,
            kind="signal_box",
            guide_ref="FT01",
            start_min=780,
            end_min=840,
        )
    with pytest.raises(ValidationError, match="past"):
        add_tour(line_store, tour_on=date(2026, 5, 1))
    with pytest.raises(ValidationError, match="capacity"):
        add_tour(line_store, capacity=13, start_min=780, end_min=840)


def test_yard_walk_section_and_possession(line_store: Store) -> None:
    setup_guides(line_store)
    with pytest.raises(ValidationError, match="names the section"):
        add_tour(line_store, kind="yard_walk", guide_ref="SH01")
    # S2 runs Bexhill-Cinderford; it does not touch Alport.
    with pytest.raises(ConflictError, match="does not touch"):
        add_tour(line_store, kind="yard_walk", guide_ref="SH01", section_ref="S2")
    infrastructure.plan_possession(
        line_store,
        ACTOR,
        section="S1",
        on=DAY,
        starts_min=630,
        ends_min=720,
        reason="rail renewal",
    )
    with pytest.raises(ConflictError, match="under possession"):
        add_tour(line_store, kind="yard_walk", guide_ref="SH01", section_ref="S1")
    view = add_tour(
        line_store,
        kind="yard_walk",
        guide_ref="SH01",
        section_ref="S1",
        start_min=780,
        end_min=870,
    )
    assert view["section"] == "S1" and view["capacity"] == 15


def test_booking_capacity_and_age(line_store: Store) -> None:
    setup_guides(line_store)
    add_tour(line_store)
    view = book(line_store)
    assert view["code"] == "TOBK0001"
    assert view["price_cents"] == 6000
    assert view["deposit_due_cents"] == 1500
    with pytest.raises(ValidationError, match="at least 8"):
        book(line_store, lead_name="Young", party_size=2, youngest_age=7)
    with pytest.raises(ConflictError, match="places left"):
        book(line_store, lead_name="Big", party_size=9)
    book(line_store, lead_name="Fills It", party_size=8)
    show = tours.show_tour(line_store, "TOUR0001", on=ON)
    assert show["heads_booked"] == 12 and show["places_left"] == 0
    assert len(show["booking_rows"]) == 2


def test_payment_confirm_complete(line_store: Store) -> None:
    setup_guides(line_store)
    add_tour(line_store)
    book(line_store)
    with pytest.raises(ConflictError, match="deposit"):
        tours.confirm_booking(line_store, ACTOR, "TOBK0001", on=ON)
    tours.pay(line_store, ACTOR, "TOBK0001", amount_cents=1500, on=ON)
    view = tours.confirm_booking(line_store, ACTOR, "TOBK0001", on=ON)
    assert view["status"] == "confirmed"
    with pytest.raises(ConflictError, match="overpays"):
        tours.pay(line_store, ACTOR, "TOBK0001", amount_cents=4501, on=ON)
    view = tours.confirm_tour(line_store, ACTOR, "TOUR0001", on=ON)
    assert view["status"] == "confirmed" and view["heads_confirmed"] == 4
    with pytest.raises(ConflictError, match="not run yet"):
        tours.complete(line_store, ACTOR, "TOUR0001", on=ON)
    with pytest.raises(ConflictError, match="owe their balance"):
        tours.complete(line_store, ACTOR, "TOUR0001", on=DAY)
    tours.pay(line_store, ACTOR, "TOBK0001", amount_cents=4500, on=DAY)
    view = tours.complete(line_store, ACTOR, "TOUR0001", on=DAY)
    assert view["status"] == "completed" and view["attended_heads"] == 4
    assert tours.show_booking(line_store, "TOBK0001", on=DAY)["status"] == "attended"
    report = tours.report(line_store, on=DAY)
    assert report["taken_cents"] == 6000
    assert report["heads_attended"] == 4


def test_min_group_and_held_places(line_store: Store) -> None:
    setup_guides(line_store)
    add_tour(line_store)
    book(line_store, party_size=3)
    tours.pay(line_store, ACTOR, "TOBK0001", amount_cents=4500, on=ON)
    tours.confirm_booking(line_store, ACTOR, "TOBK0001", on=ON)
    with pytest.raises(ConflictError, match="needs 4 confirmed"):
        tours.confirm_tour(line_store, ACTOR, "TOUR0001", on=ON)
    book(line_store, lead_name="One More", party_size=1)
    tours.pay(line_store, ACTOR, "TOBK0002", amount_cents=375, on=ON)
    tours.confirm_booking(line_store, ACTOR, "TOBK0002", on=ON)
    tours.confirm_tour(line_store, ACTOR, "TOUR0001", on=ON)
    # A late booking with no deposit holds a place and blocks completion.
    book(line_store, lead_name="Late", party_size=1)
    with pytest.raises(ConflictError, match="unconfirmed bookings"):
        tours.complete(line_store, ACTOR, "TOUR0001", on=DAY)


def test_cancel_refunds(line_store: Store) -> None:
    setup_guides(line_store)
    add_tour(line_store)
    book(line_store)
    tours.pay(line_store, ACTOR, "TOBK0001", amount_cents=6000, on=ON)
    view = tours.cancel_booking(
        line_store, ACTOR, "TOBK0001", reason="ill", on=date(2026, 6, 25)
    )  # 9 days' notice
    assert view["refund_cents"] == 3000
    book(line_store, lead_name="Late", party_size=2)
    tours.pay(line_store, ACTOR, "TOBK0002", amount_cents=3000, on=ON)
    view = tours.cancel_booking(
        line_store, ACTOR, "TOBK0002", reason="ill", on=date(2026, 7, 1)
    )  # 3 days
    assert view["refund_cents"] == 0
    # The railway cancelling refunds in full whatever the notice.
    book(line_store, lead_name="Unlucky", party_size=2)
    tours.pay(line_store, ACTOR, "TOBK0003", amount_cents=3000, on=ON)
    view = tours.cancel_tour(
        line_store, ACTOR, "TOUR0001", reason="boiler washout", on=date(2026, 7, 3)
    )
    assert view["status"] == "cancelled" and view["refunded_cents"] == 6000
    booking = tours.show_booking(line_store, "TOBK0003", on=DAY)
    assert booking["status"] == "cancelled" and booking["refund_cents"] == 3000
    with pytest.raises(ConflictError, match="not on sale"):
        book(line_store, lead_name="Too Late", party_size=1)


def test_reschedule_due_and_no_show(line_store: Store) -> None:
    setup_guides(line_store)
    add_tour(line_store)
    book(line_store, party_size=2)
    due = tours.due_list(line_store, on=date(2026, 6, 30))
    assert due["deposit_outstanding"][0]["code"] == "TOBK0001"
    assert due["below_min_group_within_week"] == ["TOUR0001"]
    view = tours.reschedule(
        line_store, ACTOR, "TOUR0001", tour_on=date(2026, 8, 1), on=ON
    )
    assert view["tour_on"] == "2026-08-01"
    with pytest.raises(ValidationError, match="past"):
        tours.reschedule(line_store, ACTOR, "TOUR0001", tour_on=date(2026, 5, 1), on=ON)
    rows = tours.list_tours(line_store, status="scheduled", on=ON)
    assert [r["code"] for r in rows] == ["TOUR0001"]
    with pytest.raises(ValidationError):
        tours.list_tours(line_store, status="maybe", on=ON)
    with pytest.raises(ConflictError, match="not run yet"):
        tours.no_show(line_store, ACTOR, "TOBK0001", on=ON)
    tours.pay(line_store, ACTOR, "TOBK0001", amount_cents=750, on=ON)
    view = tours.no_show(line_store, ACTOR, "TOBK0001", on=date(2026, 8, 1))
    assert view["status"] == "no_show" and view["refund_cents"] == 0
    with pytest.raises(ConflictError, match="no_show"):
        tours.pay(line_store, ACTOR, "TOBK0001", amount_cents=1, on=DAY)


def test_actor_required(line_store: Store) -> None:
    setup_guides(line_store)
    with pytest.raises(ValidationError, match="actor"):
        tours.add_tour(
            line_store,
            None,
            kind="shed_tour",
            guide_ref="FT01",
            station_ref="ALP",
            tour_on=DAY,
            start_min=600,
            end_min=690,
            price_per_head_cents=1500,
            on=ON,
        )
