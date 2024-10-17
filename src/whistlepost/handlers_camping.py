"""CLI handlers for camping coaches and holiday lets."""

from __future__ import annotations

import argparse
from typing import Any

from . import camping
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _rates(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.rate_card()


def _coach_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.add_coach(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        station_ref=args.station,
        vehicle_ref=args.vehicle,
        berths=args.berths,
        bedrooms=args.bedrooms,
        has_shower=bool(args.shower),
        has_kitchen=bool(args.kitchen),
        heating=args.heating or "none",
        dogs_allowed=bool(args.dogs_allowed),
        peak_rate_cents=parse_money_cents(args.peak_rate),
        offpeak_rate_cents=parse_money_cents(args.offpeak_rate),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _coach_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.set_coach_status(
        store,
        args.actor,
        args.coach,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _coach_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = camping.list_coaches(
        store,
        status=args.status,
        station_ref=args.station,
        availability=args.availability,
        on=optional_on(args),
    )
    return {"coaches": rows, "count": len(rows)}


def _coach_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.show_coach(store, args.coach, on=optional_on(args))


def _booking_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.create_booking(
        store,
        args.actor,
        coach_ref=args.coach,
        guest_name=args.guest,
        guest_email=args.email or "",
        customer_ref=args.customer,
        adults=args.adults if args.adults is not None else 2,
        children=args.children or 0,
        dogs=args.dogs or 0,
        checkin_on=parse_date(args.checkin),
        checkout_on=parse_date(args.checkout),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _booking_reserve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.reserve_booking(
        store, args.actor, args.booking, on=optional_on(args)
    )


def _booking_confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.confirm_booking(
        store, args.actor, args.booking, on=optional_on(args)
    )


def _booking_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.cancel_booking(
        store, args.actor, args.booking, reason=args.reason, on=optional_on(args)
    )


def _booking_no_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.mark_no_show(
        store, args.actor, args.booking, reason=args.reason, on=optional_on(args)
    )


def _booking_check_in(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.check_in(store, args.actor, args.booking, on=optional_on(args))


def _booking_check_out(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.check_out(
        store,
        args.actor,
        args.booking,
        damage_cents=parse_money_cents(args.damage) if args.damage else 0,
        condition_notes=args.condition or "",
        approved_by=args.approved_by or "",
        on=optional_on(args),
    )


def _booking_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = camping.list_bookings(
        store, status=args.status, coach_ref=args.coach, on=optional_on(args)
    )
    return {"bookings": rows, "count": len(rows)}


def _booking_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.show_booking(store, args.booking, on=optional_on(args))


def _payment_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.record_payment(
        store,
        args.actor,
        args.booking,
        amount_cents=parse_money_cents(args.amount),
        method=args.method or "bank_transfer",
        reference=args.reference or "",
        paid_on=parse_date(args.paid_on) if args.paid_on else None,
        on=optional_on(args),
    )


def _payment_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = camping.list_payments(store, booking_ref=args.booking)
    return {"payments": rows, "count": len(rows)}


def _closure_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.add_closure(
        store,
        args.actor,
        coach_ref=args.coach,
        kind=args.kind,
        starts_on=parse_date(args.starts_on),
        ends_on=parse_date(args.ends_on),
        reason=args.reason,
        on=optional_on(args),
    )


def _closure_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.cancel_closure(
        store, args.actor, args.closure, reason=args.reason, on=optional_on(args)
    )


def _closure_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = camping.list_closures(
        store, coach_ref=args.coach, status=args.status, on=optional_on(args)
    )
    return {"closures": rows, "count": len(rows)}


def _turnaround_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.add_turnaround(
        store,
        args.actor,
        coach_ref=args.coach,
        due_on=parse_date(args.due_on),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _turnaround_task(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.record_turnaround_task(
        store, args.actor, args.turnaround, args.task, on=optional_on(args)
    )


def _turnaround_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.complete_turnaround(
        store, args.actor, args.turnaround, on=optional_on(args)
    )


def _turnaround_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.cancel_turnaround(
        store,
        args.actor,
        args.turnaround,
        reason=args.reason,
        on=optional_on(args),
    )


def _turnaround_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = camping.list_turnarounds(
        store, coach_ref=args.coach, status=args.status, on=optional_on(args)
    )
    return {"turnarounds": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.due_list(
        store,
        on=optional_on(args),
        within_days=args.within_days if args.within_days is not None else 14,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return camping.report(store, on=optional_on(args), year=args.year)


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "camping", help="camping coaches let as holiday accommodation"
    )
    sub = cmd.add_subparsers(dest="camping_command", required=True)

    rates = sub.add_parser("rates", help="show extras, deposit and refund rules")
    rates.set_defaults(handler=_rates)

    coach = sub.add_parser("coach-add", help="register a camping coach")
    coach.add_argument("code")
    coach.add_argument("--name", required=True)
    coach.add_argument("--station", required=True, help="station code")
    coach.add_argument("--vehicle", help="carriage number it was converted from")
    coach.add_argument("--berths", type=int, required=True)
    coach.add_argument("--bedrooms", type=int, required=True)
    coach.add_argument("--shower", action="store_true")
    coach.add_argument("--kitchen", action="store_true")
    coach.add_argument("--heating", help="none, electric, gas or stove")
    coach.add_argument("--dogs-allowed", action="store_true")
    coach.add_argument("--peak-rate", required=True, help="nightly, e.g. 120.00")
    coach.add_argument("--offpeak-rate", required=True, help="nightly, e.g. 80.00")
    coach.add_argument("--notes")
    coach.add_argument("--on")
    coach.set_defaults(handler=_coach_add)

    cstatus = sub.add_parser("coach-status", help="retire or revive a coach")
    cstatus.add_argument("coach")
    cstatus.add_argument("status", help="active or retired")
    cstatus.add_argument("--reason")
    cstatus.add_argument("--on")
    cstatus.set_defaults(handler=_coach_status)

    clist = sub.add_parser("coach-list", help="list camping coaches")
    clist.add_argument("--status")
    clist.add_argument("--station")
    clist.add_argument("--availability")
    clist.add_argument("--on")
    clist.set_defaults(handler=_coach_list)

    cshow = sub.add_parser("coach-show", help="show a coach and its bookings")
    cshow.add_argument("coach")
    cshow.add_argument("--on")
    cshow.set_defaults(handler=_coach_show)

    booking = sub.add_parser("booking-add", help="open a booking enquiry")
    booking.add_argument("--coach", required=True)
    booking.add_argument("--guest", required=True)
    booking.add_argument("--email")
    booking.add_argument("--customer", help="billing customer code")
    booking.add_argument("--adults", type=int)
    booking.add_argument("--children", type=int)
    booking.add_argument("--dogs", type=int)
    booking.add_argument("--checkin", required=True)
    booking.add_argument("--checkout", required=True)
    booking.add_argument("--notes")
    booking.add_argument("--on")
    booking.set_defaults(handler=_booking_add)

    reserve = sub.add_parser("booking-reserve", help="hold the dates for 7 days")
    reserve.add_argument("booking")
    reserve.add_argument("--on")
    reserve.set_defaults(handler=_booking_reserve)

    confirm = sub.add_parser("booking-confirm", help="confirm and freeze the price")
    confirm.add_argument("booking")
    confirm.add_argument("--on")
    confirm.set_defaults(handler=_booking_confirm)

    cancel = sub.add_parser("booking-cancel", help="cancel before arrival")
    cancel.add_argument("booking")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_booking_cancel)

    no_show = sub.add_parser("booking-no-show", help="mark a guest who never came")
    no_show.add_argument("booking")
    no_show.add_argument("--reason", required=True)
    no_show.add_argument("--on")
    no_show.set_defaults(handler=_booking_no_show)

    check_in = sub.add_parser(
        "booking-check-in", help="hand over (paid up, turned round)"
    )
    check_in.add_argument("booking")
    check_in.add_argument("--on")
    check_in.set_defaults(handler=_booking_check_in)

    check_out = sub.add_parser("booking-check-out", help="take back and settle damage")
    check_out.add_argument("booking")
    check_out.add_argument("--damage", help="damage charge, e.g. 40.00")
    check_out.add_argument("--condition", help="condition notes")
    check_out.add_argument(
        "--approved-by", help="second actor for a large damage charge"
    )
    check_out.add_argument("--on")
    check_out.set_defaults(handler=_booking_check_out)

    blist = sub.add_parser("booking-list", help="list bookings")
    blist.add_argument("--status")
    blist.add_argument("--coach")
    blist.add_argument("--on")
    blist.set_defaults(handler=_booking_list)

    bshow = sub.add_parser("booking-show", help="show a booking and payments")
    bshow.add_argument("booking")
    bshow.add_argument("--on")
    bshow.set_defaults(handler=_booking_show)

    payment = sub.add_parser("payment-add", help="take a booking payment")
    payment.add_argument("booking")
    payment.add_argument("--amount", required=True, help="e.g. 150.00")
    payment.add_argument("--method", help="bank_transfer, card, cash, cheque or other")
    payment.add_argument("--reference")
    payment.add_argument("--paid-on")
    payment.add_argument("--on")
    payment.set_defaults(handler=_payment_add)

    plist = sub.add_parser("payment-list", help="list booking payments")
    plist.add_argument("--booking")
    plist.set_defaults(handler=_payment_list)

    closure = sub.add_parser("closure-add", help="take a coach out of service")
    closure.add_argument("--coach", required=True)
    closure.add_argument(
        "--kind",
        required=True,
        help="maintenance, repair, inspection or refurbishment",
    )
    closure.add_argument("--starts-on", required=True)
    closure.add_argument("--ends-on", required=True, help="first day lettable again")
    closure.add_argument("--reason", required=True)
    closure.add_argument("--on")
    closure.set_defaults(handler=_closure_add)

    ccancel = sub.add_parser("closure-cancel", help="cancel a closure")
    ccancel.add_argument("closure")
    ccancel.add_argument("--reason", required=True)
    ccancel.add_argument("--on")
    ccancel.set_defaults(handler=_closure_cancel)

    closure_list = sub.add_parser("closure-list", help="list coach closures")
    closure_list.add_argument("--coach")
    closure_list.add_argument("--status")
    closure_list.add_argument("--on")
    closure_list.set_defaults(handler=_closure_list)

    turnaround = sub.add_parser("turnaround-add", help="schedule a manual turnaround")
    turnaround.add_argument("--coach", required=True)
    turnaround.add_argument("--due-on", required=True)
    turnaround.add_argument("--notes")
    turnaround.add_argument("--on")
    turnaround.set_defaults(handler=_turnaround_add)

    task = sub.add_parser("turnaround-task", help="record a turnaround task")
    task.add_argument("turnaround")
    task.add_argument("task", help="cleaning, linen, gas or water")
    task.add_argument("--on")
    task.set_defaults(handler=_turnaround_task)

    complete = sub.add_parser(
        "turnaround-complete", help="sign off a finished turnaround"
    )
    complete.add_argument("turnaround")
    complete.add_argument("--on")
    complete.set_defaults(handler=_turnaround_complete)

    tcancel = sub.add_parser("turnaround-cancel", help="cancel a turnaround")
    tcancel.add_argument("turnaround")
    tcancel.add_argument("--reason", required=True)
    tcancel.add_argument("--on")
    tcancel.set_defaults(handler=_turnaround_cancel)

    tlist = sub.add_parser("turnaround-list", help="list turnarounds")
    tlist.add_argument("--coach")
    tlist.add_argument("--status")
    tlist.add_argument("--on")
    tlist.set_defaults(handler=_turnaround_list)

    due = sub.add_parser("due", help="overdue money, today's movements, pending work")
    due.add_argument("--within-days", type=int)
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="occupancy and revenue by coach/month")
    report.add_argument("--year", type=int)
    report.add_argument("--on")
    report.set_defaults(handler=_report)
