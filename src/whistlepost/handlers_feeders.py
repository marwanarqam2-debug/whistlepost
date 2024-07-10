"""CLI handlers for heritage bus feeder services."""

from __future__ import annotations

import argparse
from typing import Any

from . import feeders
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_km_metres, parse_time_minutes


def _route_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.add_route(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        station_ref=args.station,
        terminus_town=args.terminus,
        distance_m=parse_km_metres(args.distance_km),
        scheduled_minutes=args.minutes,
        kind=args.kind or "town_link",
        on=optional_on(args),
    )


def _route_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.set_route_status(
        store,
        args.actor,
        args.route,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _stop_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.add_stop(
        store,
        args.actor,
        args.route,
        name=args.name,
        offset_minutes=args.offset,
        interchange=bool(args.interchange),
        at_station=bool(args.at_station),
        on=optional_on(args),
    )


def _stop_remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.remove_last_stop(store, args.actor, args.route, on=optional_on(args))


def _route_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = feeders.list_routes(
        store,
        status=args.status,
        kind=args.kind,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"routes": rows, "count": len(rows)}


def _route_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.show_route(store, args.route, on=optional_on(args))


def _bus_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.add_bus(
        store,
        args.actor,
        registration=args.registration,
        seats=args.seats,
        test_expires_on=parse_date(args.test_expires),
        insurance_expires_on=parse_date(args.insurance_expires),
        name=args.name or "",
        wheelchair_spaces=args.wheelchair_spaces or 0,
        step_free=bool(args.step_free),
        has_lift=bool(args.lift),
        on=optional_on(args),
    )


def _bus_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.set_bus_status(
        store,
        args.actor,
        args.bus,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _bus_renew(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.renew_bus_documents(
        store,
        args.actor,
        args.bus,
        test_expires_on=(parse_date(args.test_expires) if args.test_expires else None),
        insurance_expires_on=(
            parse_date(args.insurance_expires) if args.insurance_expires else None
        ),
        on=optional_on(args),
    )


def _bus_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = feeders.list_buses(
        store,
        status=args.status,
        accessible_only=bool(args.accessible_only),
        on=optional_on(args),
    )
    return {"buses": rows, "count": len(rows)}


def _bus_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.show_bus(store, args.bus, on=optional_on(args))


def _driver_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.add_driver(
        store,
        args.actor,
        args.person,
        licence_category=args.licence_category,
        licence_expires_on=parse_date(args.licence_expires),
        medical_expires_on=parse_date(args.medical_expires),
        max_driving_minutes=(
            args.max_driving_minutes
            if args.max_driving_minutes is not None
            else feeders.DEFAULT_MAX_DRIVING_MINUTES
        ),
        min_rest_minutes=(
            args.min_rest_minutes
            if args.min_rest_minutes is not None
            else feeders.DEFAULT_MIN_REST_MINUTES
        ),
        on=optional_on(args),
    )


def _driver_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.set_driver_status(
        store,
        args.actor,
        args.driver,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _driver_renew(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.renew_driver_documents(
        store,
        args.actor,
        args.driver,
        licence_expires_on=(
            parse_date(args.licence_expires) if args.licence_expires else None
        ),
        medical_expires_on=(
            parse_date(args.medical_expires) if args.medical_expires else None
        ),
        licence_category=args.licence_category,
        on=optional_on(args),
    )


def _driver_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = feeders.list_drivers(store, status=args.status, on=optional_on(args))
    return {"drivers": rows, "count": len(rows)}


def _driver_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.show_driver(store, args.driver, on=optional_on(args))


def _driver_day(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.driver_day(store, args.driver, on_date=parse_date(args.date))


def _trip_schedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.schedule_trip(
        store,
        args.actor,
        args.route,
        trip_date=parse_date(args.date),
        depart_min=parse_time_minutes(args.departs),
        direction=args.direction or "to_station",
        bus_ref=args.bus,
        driver_ref=args.driver,
        service_ref=args.service,
        on=optional_on(args),
    )


def _trip_assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.assign_trip(
        store, args.actor, args.trip, bus_ref=args.bus, driver_ref=args.driver
    )


def _trip_disrupt(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.mark_disrupted(store, args.actor, args.trip, reason=args.reason)


def _trip_clear_disruption(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.clear_disruption(store, args.actor, args.trip)


def _trip_swap_bus(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.swap_bus(store, args.actor, args.trip, args.bus, reason=args.reason)


def _trip_boarding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.start_boarding(
        store,
        args.actor,
        args.trip,
        at_min=parse_time_minutes(args.at) if args.at else None,
    )


def _trip_depart(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.depart_trip(
        store,
        args.actor,
        args.trip,
        at_min=parse_time_minutes(args.at) if args.at else None,
    )


def _trip_arrive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.arrive_trip(
        store,
        args.actor,
        args.trip,
        at_min=parse_time_minutes(args.at) if args.at else None,
    )


def _trip_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.cancel_trip(store, args.actor, args.trip, reason=args.reason)


def _trip_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = feeders.list_trips(
        store,
        route_ref=args.route,
        status=args.status,
        on_date=parse_date(args.date) if args.date else None,
        from_date=parse_date(args.from_date) if args.from_date else None,
        to_date=parse_date(args.to_date) if args.to_date else None,
        bus_ref=args.bus,
        driver_ref=args.driver,
        disrupted_only=bool(args.disrupted_only),
    )
    return {"trips": rows, "count": len(rows)}


def _trip_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.show_trip(store, args.trip)


def _booking_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.book_passengers(
        store,
        args.actor,
        args.trip,
        passenger_name=args.passenger,
        party_size=args.party or 1,
        wheelchair_spaces=args.wheelchair_spaces or 0,
        fare_class=args.fare_class or "adult",
        paid=bool(args.payment_method),
        payment_method=args.payment_method or "",
    )


def _booking_pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.pay_booking(
        store, args.actor, args.booking, payment_method=args.payment_method
    )


def _booking_check_in(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.check_in_booking(store, args.actor, args.booking)


def _booking_no_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.mark_no_show(store, args.actor, args.booking)


def _booking_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.cancel_booking(
        store, args.actor, args.booking, reason=args.reason or ""
    )


def _booking_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = feeders.list_bookings(
        store,
        trip_ref=args.trip,
        status=args.status,
        on_date=parse_date(args.date) if args.date else None,
        unpaid_only=bool(args.unpaid_only),
    )
    return {"bookings": rows, "count": len(rows)}


def _booking_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.show_booking(store, args.booking)


def _revenue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.revenue_summary(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        route_ref=args.route,
    )


def _expiring(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = feeders.expiring_documents(
        store,
        on=optional_on(args),
        within_days=(
            args.within_days
            if args.within_days is not None
            else feeders.EXPIRY_WINDOW_DAYS
        ),
    )
    return {"documents": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feeders.report(
        store,
        on=optional_on(args),
        within_days=(
            args.within_days
            if args.within_days is not None
            else feeders.EXPIRY_WINDOW_DAYS
        ),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "feeder", help="heritage bus feeder routes, trips and bookings"
    )
    sub = cmd.add_subparsers(dest="feeder_command", required=True)

    route = sub.add_parser("route-add", help="add a feeder route")
    route.add_argument("code")
    route.add_argument("name")
    route.add_argument("--station", required=True, help="home station code")
    route.add_argument("--terminus", required=True, help="terminus town")
    route.add_argument("--distance-km", required=True, help="e.g. 12.5")
    route.add_argument(
        "--minutes", type=int, required=True, help="scheduled minutes end to end"
    )
    route.add_argument(
        "--kind",
        help="town_link, mainline_link, park_and_ride or event_shuttle",
    )
    route.add_argument("--on")
    route.set_defaults(handler=_route_add)

    rstatus = sub.add_parser("route-status", help="suspend, retire or revive a route")
    rstatus.add_argument("route")
    rstatus.add_argument("status", help="active, suspended or retired")
    rstatus.add_argument("--reason", required=True)
    rstatus.add_argument("--on")
    rstatus.set_defaults(handler=_route_status)

    stop = sub.add_parser("stop-add", help="append a stop to a route")
    stop.add_argument("route")
    stop.add_argument("name")
    stop.add_argument(
        "--offset",
        type=int,
        required=True,
        help="minutes from the terminus towards the station",
    )
    stop.add_argument("--interchange", action="store_true")
    stop.add_argument("--at-station", action="store_true")
    stop.add_argument("--on")
    stop.set_defaults(handler=_stop_add)

    stop_remove = sub.add_parser(
        "stop-remove", help="remove the last stop from a route"
    )
    stop_remove.add_argument("route")
    stop_remove.add_argument("--on")
    stop_remove.set_defaults(handler=_stop_remove)

    rlist = sub.add_parser("route-list", help="list feeder routes")
    rlist.add_argument("--status")
    rlist.add_argument("--kind")
    rlist.add_argument("--station")
    rlist.add_argument("--on")
    rlist.set_defaults(handler=_route_list)

    rshow = sub.add_parser("route-show", help="show a route and its stops")
    rshow.add_argument("route")
    rshow.add_argument("--on")
    rshow.set_defaults(handler=_route_show)

    bus = sub.add_parser("bus-add", help="add a feeder bus")
    bus.add_argument("registration")
    bus.add_argument("--seats", type=int, required=True)
    bus.add_argument("--test-expires", required=True, help="YYYY-MM-DD")
    bus.add_argument("--insurance-expires", required=True, help="YYYY-MM-DD")
    bus.add_argument("--name")
    bus.add_argument("--wheelchair-spaces", type=int)
    bus.add_argument("--step-free", action="store_true")
    bus.add_argument("--lift", action="store_true")
    bus.add_argument("--on")
    bus.set_defaults(handler=_bus_add)

    bstatus = sub.add_parser("bus-status", help="take a bus off the road")
    bstatus.add_argument("bus", help="bus code or registration")
    bstatus.add_argument("status", help="active, off_road or retired")
    bstatus.add_argument("--reason", required=True)
    bstatus.add_argument("--on")
    bstatus.set_defaults(handler=_bus_status)

    brenew = sub.add_parser("bus-renew", help="renew bus test/insurance")
    brenew.add_argument("bus")
    brenew.add_argument("--test-expires")
    brenew.add_argument("--insurance-expires")
    brenew.add_argument("--on")
    brenew.set_defaults(handler=_bus_renew)

    blist = sub.add_parser("bus-list", help="list feeder buses")
    blist.add_argument("--status")
    blist.add_argument("--accessible-only", action="store_true")
    blist.add_argument("--on")
    blist.set_defaults(handler=_bus_list)

    bshow = sub.add_parser("bus-show", help="show a feeder bus")
    bshow.add_argument("bus")
    bshow.add_argument("--on")
    bshow.set_defaults(handler=_bus_show)

    driver = sub.add_parser("driver-add", help="put a person on the driving list")
    driver.add_argument("person", help="person code from the crew roster")
    driver.add_argument("--licence-category", required=True, help="D or D1")
    driver.add_argument("--licence-expires", required=True)
    driver.add_argument("--medical-expires", required=True)
    driver.add_argument("--max-driving-minutes", type=int)
    driver.add_argument("--min-rest-minutes", type=int)
    driver.add_argument("--on")
    driver.set_defaults(handler=_driver_add)

    dstatus = sub.add_parser("driver-status", help="suspend or reinstate a driver")
    dstatus.add_argument("driver")
    dstatus.add_argument("status", help="active or suspended")
    dstatus.add_argument("--reason", required=True)
    dstatus.add_argument("--on")
    dstatus.set_defaults(handler=_driver_status)

    drenew = sub.add_parser("driver-renew", help="renew licence/medical")
    drenew.add_argument("driver")
    drenew.add_argument("--licence-expires")
    drenew.add_argument("--medical-expires")
    drenew.add_argument("--licence-category", help="upgrade D1 to D")
    drenew.add_argument("--on")
    drenew.set_defaults(handler=_driver_renew)

    dlist = sub.add_parser("driver-list", help="list feeder drivers")
    dlist.add_argument("--status")
    dlist.add_argument("--on")
    dlist.set_defaults(handler=_driver_list)

    dshow = sub.add_parser("driver-show", help="show a feeder driver")
    dshow.add_argument("driver")
    dshow.add_argument("--on")
    dshow.set_defaults(handler=_driver_show)

    dday = sub.add_parser("driver-day", help="a driver's trips, hours and rest")
    dday.add_argument("driver")
    dday.add_argument("--date", required=True)
    dday.set_defaults(handler=_driver_day)

    trip = sub.add_parser("trip-schedule", help="schedule a feeder trip")
    trip.add_argument("route")
    trip.add_argument("--date", required=True)
    trip.add_argument("--departs", required=True, help="HH:MM")
    trip.add_argument("--direction", help="to_station or from_station")
    trip.add_argument("--bus")
    trip.add_argument("--driver")
    trip.add_argument("--service", help="connecting train service code")
    trip.add_argument("--on")
    trip.set_defaults(handler=_trip_schedule)

    assign = sub.add_parser("trip-assign", help="assign bus and/or driver")
    assign.add_argument("trip")
    assign.add_argument("--bus")
    assign.add_argument("--driver")
    assign.set_defaults(handler=_trip_assign)

    disrupt = sub.add_parser("trip-disrupt", help="mark a trip disrupted")
    disrupt.add_argument("trip")
    disrupt.add_argument("--reason", required=True)
    disrupt.set_defaults(handler=_trip_disrupt)

    clear = sub.add_parser("trip-clear-disruption", help="clear a trip's disruption")
    clear.add_argument("trip")
    clear.set_defaults(handler=_trip_clear_disruption)

    swap = sub.add_parser("trip-swap-bus", help="swap in a replacement bus")
    swap.add_argument("trip")
    swap.add_argument("--bus", required=True)
    swap.add_argument("--reason", required=True)
    swap.set_defaults(handler=_trip_swap_bus)

    for name, help_text, handler in (
        ("trip-boarding", "start boarding a trip", _trip_boarding),
        ("trip-depart", "record actual departure", _trip_depart),
        ("trip-arrive", "record actual arrival", _trip_arrive),
    ):
        step = sub.add_parser(name, help=help_text)
        step.add_argument("trip")
        step.add_argument("--at", help="actual time HH:MM")
        step.set_defaults(handler=handler)

    tcancel = sub.add_parser("trip-cancel", help="cancel a trip")
    tcancel.add_argument("trip")
    tcancel.add_argument("--reason", required=True)
    tcancel.set_defaults(handler=_trip_cancel)

    tlist = sub.add_parser("trip-list", help="list feeder trips")
    tlist.add_argument("--route")
    tlist.add_argument("--status")
    tlist.add_argument("--date")
    tlist.add_argument("--from", dest="from_date")
    tlist.add_argument("--to", dest="to_date")
    tlist.add_argument("--bus")
    tlist.add_argument("--driver")
    tlist.add_argument("--disrupted-only", action="store_true")
    tlist.set_defaults(handler=_trip_list)

    tshow = sub.add_parser("trip-show", help="show a trip and its bookings")
    tshow.add_argument("trip")
    tshow.set_defaults(handler=_trip_show)

    booking = sub.add_parser("booking-add", help="book passengers on a trip")
    booking.add_argument("trip")
    booking.add_argument("--passenger", required=True)
    booking.add_argument("--party", type=int)
    booking.add_argument("--wheelchair-spaces", type=int)
    booking.add_argument("--fare-class", help="adult, concession or child")
    booking.add_argument(
        "--payment-method", help="card, cash, voucher or pass; omit if unpaid"
    )
    booking.set_defaults(handler=_booking_add)

    pay = sub.add_parser("booking-pay", help="take payment for a booking")
    pay.add_argument("booking")
    pay.add_argument("--payment-method", required=True)
    pay.set_defaults(handler=_booking_pay)

    check_in = sub.add_parser("booking-check-in", help="check a party in")
    check_in.add_argument("booking")
    check_in.set_defaults(handler=_booking_check_in)

    no_show = sub.add_parser("booking-no-show", help="mark a party no-show")
    no_show.add_argument("booking")
    no_show.set_defaults(handler=_booking_no_show)

    bcancel = sub.add_parser("booking-cancel", help="cancel a booking")
    bcancel.add_argument("booking")
    bcancel.add_argument("--reason")
    bcancel.set_defaults(handler=_booking_cancel)

    bklist = sub.add_parser("booking-list", help="list feeder bookings")
    bklist.add_argument("--trip")
    bklist.add_argument("--status")
    bklist.add_argument("--date")
    bklist.add_argument("--unpaid-only", action="store_true")
    bklist.set_defaults(handler=_booking_list)

    bkshow = sub.add_parser("booking-show", help="show a feeder booking")
    bkshow.add_argument("booking")
    bkshow.set_defaults(handler=_booking_show)

    revenue = sub.add_parser(
        "revenue", help="passengers, load and revenue by route and date"
    )
    revenue.add_argument("--from", dest="from_date", required=True)
    revenue.add_argument("--to", dest="to_date", required=True)
    revenue.add_argument("--route")
    revenue.set_defaults(handler=_revenue)

    expiring = sub.add_parser("expiring", help="bus and driver papers due or overdue")
    expiring.add_argument("--within-days", type=int)
    expiring.add_argument("--on")
    expiring.set_defaults(handler=_expiring)

    report = sub.add_parser("report", help="routes, trips, load, money, papers")
    report.add_argument("--within-days", type=int)
    report.add_argument("--on")
    report.set_defaults(handler=_report)
