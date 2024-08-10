from datetime import date

import pytest
from conftest import ACTOR
from test_crew import plan_train, qualified
from test_trains import ON, ready_passenger

from whistlepost import billing, crew, events, groups, tickets, trains, weather
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

OPEN = date(2024, 5, 1)
CLOSE = date(2024, 6, 5)


def setup_event(store: Store, *, roster: bool = True, confirm: bool = True) -> dict:
    ready_passenger(store)
    plan_train(store, code="SANTA1", kind="special")
    if confirm:
        trains.set_service_status(store, ACTOR, "SANTA1", "confirmed", on=ON)
    billing.add_customer(store, ACTOR, name="Friends of the Line", kind="organisation")
    if roster:
        for code, role in (
            ("DRV1", "driver"),
            ("FIR1", "fireman"),
            ("GRD1", "guard"),
            ("STM1", "station_master"),
            ("TIX1", "ticket_inspector"),
        ):
            qualified(store, code, role)
            crew.assign_crew(
                store, ACTOR, service_ref="SANTA1", person_ref=code, role=role, on=ON
            )
    return events.create_event(
        store,
        ACTOR,
        service_ref="SANTA1",
        theme="santa_special",
        title="Santa Special",
        capacity=100,
        ticket_price_cents=2500,
        sales_open_on=OPEN,
        sales_close_on=CLOSE,
        organiser="C0001",
        event_fee_cents=50000,
        service_date=ON,
    )


def test_event_create_rules(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store)  # timetabled 2A01
    with pytest.raises(FitnessError, match="special service"):
        events.create_event(
            line_store,
            ACTOR,
            service_ref="2A01",
            theme="gala",
            title="Gala",
            capacity=50,
            ticket_price_cents=2000,
            sales_open_on=OPEN,
            sales_close_on=CLOSE,
            service_date=ON,
        )
    plan_train(line_store, code="SANTA1", depart=780, arrive=840, kind="special")
    with pytest.raises(FitnessError, match="exceeds the formation's 128 seats"):
        events.create_event(
            line_store,
            ACTOR,
            service_ref="SANTA1",
            theme="gala",
            title="Gala",
            capacity=129,
            ticket_price_cents=2000,
            sales_open_on=OPEN,
            sales_close_on=CLOSE,
            service_date=ON,
        )
    with pytest.raises(ValidationError, match="organiser"):
        events.create_event(
            line_store,
            ACTOR,
            service_ref="SANTA1",
            theme="gala",
            title="Gala",
            capacity=50,
            ticket_price_cents=2000,
            sales_open_on=OPEN,
            sales_close_on=CLOSE,
            event_fee_cents=10000,
            service_date=ON,
        )


def test_publish_checks_crew_and_invoices_fee(line_store: Store) -> None:
    view = setup_event(line_store, roster=False)
    assert view["code"] == "EVT0001" and view["status"] == "draft"
    assert view["required_roles"] == [
        "driver",
        "fireman",
        "guard",
        "station_master",
        "ticket_inspector",
    ]
    assert "no driver rostered" in view["crew_gaps"]
    with pytest.raises(FitnessError, match="no station_master rostered"):
        events.publish_event(line_store, ACTOR, "EVT0001", on=OPEN)
    for code, role in (
        ("DRV1", "driver"),
        ("FIR1", "fireman"),
        ("GRD1", "guard"),
        ("STM1", "station_master"),
        ("TIX1", "ticket_inspector"),
    ):
        qualified(line_store, code, role)
        crew.assign_crew(
            line_store, ACTOR, service_ref="SANTA1", person_ref=code, role=role, on=ON
        )
    view = events.publish_event(line_store, ACTOR, "EVT0001", on=OPEN)
    assert view["status"] == "on_sale"
    assert view["crew_gaps"] == []
    fee = view["invoices"][0]
    assert fee["source_type"] == "event_fee"
    assert fee["total_cents"] == 50000
    assert fee["due_on"] == "2024-05-15"


def test_publish_blocked_by_weather_closure(line_store: Store) -> None:
    setup_event(line_store)
    weather.impose_restriction(
        line_store,
        ACTOR,
        section="S1",
        cause="flood",
        kind="closure",
        starts_on=ON,
        starts_min=540,
        ends_on=ON,
        ends_min=720,
        reason="washout",
    )
    with pytest.raises(FitnessError, match="closed by weather"):
        events.publish_event(line_store, ACTOR, "EVT0001", on=OPEN)
    weather.lift_restriction(
        line_store, ACTOR, "WR0001", on=ON, minute=560, reason="water receded"
    )
    assert events.publish_event(line_store, ACTOR, "EVT0001", on=OPEN)["status"] == (
        "on_sale"
    )


def test_event_sales_capacity_and_channel_exclusivity(line_store: Store) -> None:
    setup_event(line_store)
    events.publish_event(line_store, ACTOR, "EVT0001", on=OPEN)
    with pytest.raises(ConflictError, match="sales open"):
        events.book_event(
            line_store,
            ACTOR,
            "EVT0001",
            customer_name="Early",
            party_size=2,
            on=date(2024, 4, 30),
        )
    booking = events.book_event(
        line_store, ACTOR, "EVT0001", customer_name="The Patels", party_size=4, on=OPEN
    )
    assert booking["reference"] == "EVB-000001"
    assert booking["total_cents"] == 10000
    big = events.book_event(
        line_store, ACTOR, "EVT0001", customer_name="Coach Co", party_size=50, on=OPEN
    )
    events.amend_event_booking(line_store, ACTOR, big["reference"], party_size=48)
    with pytest.raises(FitnessError, match="only 48 of 100 event seats"):
        events.book_event(
            line_store, ACTOR, "EVT0001", customer_name="Late", party_size=50, on=OPEN
        )
    # Ordinary and group sales cannot touch the event service.
    tickets.add_fare(
        line_store,
        ACTOR,
        code="AD-RTN",
        name="Adult return",
        category="adult",
        journey="return",
        price_cents=1800,
    )
    with pytest.raises(ConflictError, match="book through the event"):
        tickets.create_booking(
            line_store,
            ACTOR,
            service_ref="SANTA1",
            fare_ref="AD-RTN",
            customer_name="Sam",
            party_size=2,
            on=ON,
        )
    with pytest.raises(ConflictError, match="through the event"):
        groups.create_group(
            line_store,
            ACTOR,
            customer="C0001",
            service_ref="SANTA1",
            lines=[("AD-RTN", 20)],
            service_date=ON,
            on=OPEN,
        )
    avail = tickets.availability(line_store, "SANTA1", on=ON)
    assert avail["taken"] == 52


def test_event_booking_refunds_checkin_and_completion(line_store: Store) -> None:
    setup_event(line_store)
    view = events.publish_event(line_store, ACTOR, "EVT0001", on=OPEN)
    booking = events.book_event(
        line_store, ACTOR, "EVT0001", customer_name="Jo", party_size=2, on=OPEN
    )
    events.set_event_booking_status(
        line_store, ACTOR, booking["reference"], "paid", on=OPEN
    )
    with pytest.raises(ConflictError, match="check-in is on the day"):
        events.set_event_booking_status(
            line_store, ACTOR, booking["reference"], "checked_in", on=CLOSE
        )
    checked = events.set_event_booking_status(
        line_store, ACTOR, booking["reference"], "checked_in", on=ON
    )
    assert checked["status"] == "checked_in"
    # Customer cancellation tiers on a second booking.
    other = events.book_event(
        line_store, ACTOR, "EVT0001", customer_name="Kim", party_size=2, on=OPEN
    )
    events.set_event_booking_status(
        line_store, ACTOR, other["reference"], "paid", on=OPEN
    )
    cancelled = events.set_event_booking_status(
        line_store, ACTOR, other["reference"], "cancelled", on=date(2024, 5, 30)
    )
    assert cancelled["refund_cents"] == 2500  # half at 7 days' notice
    events.close_event(line_store, ACTOR, "EVT0001")
    with pytest.raises(ConflictError, match="outstanding"):
        events.complete_event(line_store, ACTOR, "EVT0001", on=ON)
    fee = view["invoices"][0]
    billing.pay_invoice(
        line_store, ACTOR, fee["code"], amount_cents=50000, on=date(2024, 5, 10)
    )
    assert events.complete_event(line_store, ACTOR, "EVT0001", on=ON)["status"] == (
        "completed"
    )
    report = events.event_report(line_store, from_date=ON, to_date=ON)
    assert report["events"] == 1
    assert report["ticket_gross_cents"] == 5000
    assert report["fees_outstanding_cents"] == 0


def test_cancel_event_refunds_tickets_and_settles_fee(line_store: Store) -> None:
    setup_event(line_store)
    view = events.publish_event(line_store, ACTOR, "EVT0001", on=OPEN)
    fee = view["invoices"][0]
    billing.pay_invoice(line_store, ACTOR, fee["code"], amount_cents=50000, on=OPEN)
    booking = events.book_event(
        line_store, ACTOR, "EVT0001", customer_name="Jo", party_size=4, on=OPEN
    )
    events.set_event_booking_status(
        line_store, ACTOR, booking["reference"], "paid", on=OPEN
    )
    events.book_event(
        line_store, ACTOR, "EVT0001", customer_name="Unpaid", party_size=2, on=OPEN
    )
    # 16 days' notice: half the organiser fee retained, tickets in full.
    view = events.cancel_event(
        line_store, ACTOR, "EVT0001", on=date(2024, 5, 21), reason="loco failed"
    )
    assert view["status"] == "cancelled"
    assert view["ticket_refunds_cents"] == 10000
    assert view["cancellation_fee_cents"] == 25000
    assert view["refund_due_cents"] == 25000
    bookings = events.list_event_bookings(line_store, "EVT0001")
    assert all(b["status"] == "cancelled" for b in bookings)
    assert bookings[0]["refund_cents"] == 10000
    assert bookings[1]["refund_cents"] == 0
    listed = events.list_events(line_store, status="cancelled", theme="santa_special")
    assert [e["code"] for e in listed] == ["EVT0001"]
