"""CLI handlers for school and education visits."""

from __future__ import annotations

import argparse
from typing import Any

from . import education
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes


def _programme_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.add_programme(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        band=args.band,
        capacity_pupils=args.capacity,
        duration_minutes=args.duration_minutes,
        price_per_pupil_cents=parse_money_cents(args.price),
        station_ref=args.station,
        extra_adult_cents=(
            parse_money_cents(args.extra_adult) if args.extra_adult else 500
        ),
        requires_train=bool(args.requires_train),
    )


def _programme_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.set_programme_status(
        store,
        args.actor,
        args.programme,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _programme_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = education.list_programmes(
        store, band=args.band, status=args.status, station_ref=args.station
    )
    return {"programmes": rows, "count": len(rows)}


def _programme_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.show_programme(store, args.programme, on=optional_on(args))


def _book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.book_visit(
        store,
        args.actor,
        programme_ref=args.programme,
        school_name=args.school,
        visit_on=parse_date(args.visit_on),
        pupils=args.pupils,
        adults=args.adults,
        lead_teacher=args.lead_teacher or "",
        customer_ref=args.customer,
        on=optional_on(args),
    )


def _party(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.update_party(
        store,
        args.actor,
        args.visit,
        pupils=args.pupils,
        adults=args.adults,
        on=optional_on(args),
    )


def _risk(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.record_risk_assessment(
        store,
        args.actor,
        args.visit,
        sent_on=parse_date(args.sent),
        ack_on=parse_date(args.ack) if args.ack else None,
        on=optional_on(args),
    )


def _safeguarding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.assign_safeguarding_lead(
        store, args.actor, args.visit, person_ref=args.person, on=optional_on(args)
    )


def _waive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.waive_deposit(
        store, args.actor, args.visit, reason=args.reason, on=optional_on(args)
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.set_visit_status(
        store,
        args.actor,
        args.visit,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _reschedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.reschedule_visit(
        store,
        args.actor,
        args.visit,
        new_visit_on=parse_date(args.to),
        reason=args.reason or "",
        on=optional_on(args),
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.record_payment(
        store,
        args.actor,
        args.visit,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount),
        method=args.method or "bank",
        reference=args.reference or "",
        on=optional_on(args),
    )


def _refund(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.record_payment(
        store,
        args.actor,
        args.visit,
        kind="refund",
        amount_cents=parse_money_cents(args.amount),
        method=args.method or "bank",
        reference=args.reference or "",
        reason=args.reason,
        on=optional_on(args),
    )


def _session_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.add_session(
        store,
        args.actor,
        args.visit,
        kind=args.kind,
        title=args.title,
        start_min=parse_time_minutes(args.start),
        duration_minutes=args.duration_minutes,
        facilitator_ref=args.facilitator,
        station_ref=args.station,
        room_name=args.room or "",
        room_capacity=args.room_capacity,
        on=optional_on(args),
    )


def _session_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.cancel_session(
        store, args.actor, args.session, reason=args.reason or "", on=optional_on(args)
    )


def _feedback(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.record_feedback(
        store,
        args.actor,
        args.visit,
        rating=args.rating,
        would_return=bool(args.would_return),
        teacher_name=args.teacher or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = education.list_visits(
        store,
        status=args.status,
        programme_ref=args.programme,
        from_on=parse_date(args.from_on) if args.from_on else None,
        to_on=parse_date(args.to_on) if args.to_on else None,
        on=optional_on(args),
    )
    return {"visits": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.show_visit(store, args.visit, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return education.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "education", help="school visits, ratios, fees and timetables"
    )
    sub = cmd.add_subparsers(dest="education_command", required=True)

    add = sub.add_parser("programme-add", help="add a visit programme")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument(
        "--band",
        required=True,
        help="early_years, primary, secondary, post16 or adult_learning",
    )
    add.add_argument("--capacity", type=int, required=True, help="max pupils")
    add.add_argument("--duration-minutes", type=int, required=True)
    add.add_argument("--price", required=True, help="price per pupil, e.g. 6.50")
    add.add_argument("--extra-adult", help="extra adult charge, e.g. 5.00")
    add.add_argument("--station", required=True, help="home station")
    add.add_argument("--requires-train", action="store_true")
    add.set_defaults(handler=_programme_add)

    pstatus = sub.add_parser("programme-status", help="retire or revive a programme")
    pstatus.add_argument("programme")
    pstatus.add_argument("status", help="active or retired")
    pstatus.add_argument("--reason")
    pstatus.add_argument("--on")
    pstatus.set_defaults(handler=_programme_status)

    plist = sub.add_parser("programme-list", help="list programmes")
    plist.add_argument("--band")
    plist.add_argument("--status")
    plist.add_argument("--station")
    plist.set_defaults(handler=_programme_list)

    pshow = sub.add_parser("programme-show", help="show a programme and open visits")
    pshow.add_argument("programme")
    pshow.add_argument("--on")
    pshow.set_defaults(handler=_programme_show)

    book = sub.add_parser("book", help="book a school visit (enquiry)")
    book.add_argument("programme")
    book.add_argument("school")
    book.add_argument("--visit-on", required=True)
    book.add_argument("--pupils", type=int, required=True)
    book.add_argument("--adults", type=int, required=True)
    book.add_argument("--lead-teacher")
    book.add_argument("--customer", help="billing customer code, if invoiced")
    book.add_argument("--on")
    book.set_defaults(handler=_book)

    party = sub.add_parser("party", help="change pupil/adult numbers")
    party.add_argument("visit")
    party.add_argument("--pupils", type=int, required=True)
    party.add_argument("--adults", type=int, required=True)
    party.add_argument("--on")
    party.set_defaults(handler=_party)

    risk = sub.add_parser("risk", help="record risk assessment sent/acknowledged")
    risk.add_argument("visit")
    risk.add_argument("--sent", required=True)
    risk.add_argument("--ack")
    risk.add_argument("--on")
    risk.set_defaults(handler=_risk)

    safeguarding = sub.add_parser("safeguarding", help="name the safeguarding lead")
    safeguarding.add_argument("visit")
    safeguarding.add_argument("--person", required=True)
    safeguarding.add_argument("--on")
    safeguarding.set_defaults(handler=_safeguarding)

    waive = sub.add_parser("waive-deposit", help="waive the deposit, with reason")
    waive.add_argument("visit")
    waive.add_argument("--reason", required=True)
    waive.add_argument("--on")
    waive.set_defaults(handler=_waive)

    status = sub.add_parser("status", help="move a visit through its states")
    status.add_argument("visit")
    status.add_argument(
        "status",
        help="enquiry, provisional, confirmed, completed, cancelled or no_show",
    )
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    reschedule = sub.add_parser("reschedule", help="move a visit to a new date")
    reschedule.add_argument("visit")
    reschedule.add_argument("--to", required=True)
    reschedule.add_argument("--reason")
    reschedule.add_argument("--on")
    reschedule.set_defaults(handler=_reschedule)

    pay = sub.add_parser("pay", help="record a deposit or balance payment")
    pay.add_argument("visit")
    pay.add_argument("--kind", required=True, help="deposit or balance")
    pay.add_argument("--amount", required=True, help="e.g. 48.75")
    pay.add_argument("--method", help="cash, card, bank or cheque")
    pay.add_argument("--reference")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    refund = sub.add_parser("refund", help="refund after cancellation/no-show")
    refund.add_argument("visit")
    refund.add_argument("--amount", required=True)
    refund.add_argument("--method")
    refund.add_argument("--reference")
    refund.add_argument("--reason", required=True)
    refund.add_argument("--on")
    refund.set_defaults(handler=_refund)

    session = sub.add_parser("session-add", help="timetable a session in the day")
    session.add_argument("visit")
    session.add_argument(
        "--kind",
        required=True,
        help="arrival, station_tour, train_ride, workshop, lunch or talk",
    )
    session.add_argument("--title", required=True)
    session.add_argument("--start", required=True, help="HH:MM")
    session.add_argument("--duration-minutes", type=int, required=True)
    session.add_argument("--facilitator")
    session.add_argument("--station")
    session.add_argument("--room")
    session.add_argument("--room-capacity", type=int)
    session.add_argument("--on")
    session.set_defaults(handler=_session_add)

    scancel = sub.add_parser("session-cancel", help="cancel a timetabled session")
    scancel.add_argument("session")
    scancel.add_argument("--reason")
    scancel.add_argument("--on")
    scancel.set_defaults(handler=_session_cancel)

    feedback = sub.add_parser("feedback", help="teacher feedback after the visit")
    feedback.add_argument("visit")
    feedback.add_argument("--rating", type=int, required=True, help="1 to 5")
    feedback.add_argument("--would-return", action="store_true")
    feedback.add_argument("--teacher")
    feedback.add_argument("--notes")
    feedback.add_argument("--on")
    feedback.set_defaults(handler=_feedback)

    listing = sub.add_parser("list", help="list visits")
    listing.add_argument("--status")
    listing.add_argument("--programme")
    listing.add_argument("--from", dest="from_on")
    listing.add_argument("--to", dest="to_on")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show a visit, timetable and payments")
    show.add_argument("visit")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="unready, unpaid, refunds and feedback owed")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="pupils reached, revenue and ratings")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
