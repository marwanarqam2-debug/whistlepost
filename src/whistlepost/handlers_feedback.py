"""CLI handlers for passenger feedback and complaints."""

from __future__ import annotations

import argparse
from typing import Any

from . import feedback
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.record_feedback(
            store,
            args.actor,
            kind=args.kind,
            category=args.category,
            reporter_name=args.reporter,
            subject=args.subject,
            details=args.details,
            severity=args.severity,
            channel=args.channel,
            contact=args.contact or "",
            booking_ref=args.booking,
            service_ref=args.service,
            station_ref=args.station,
            incident_ref=args.incident,
            received_on=optional_on(args),
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "cases": feedback.list_cases(
            store, status=args.status, kind=args.kind, category=args.category
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"case": feedback.show_case(store, args.ref)}


def _assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.assign_case(
            store, args.actor, args.ref, person_ref=args.person
        )
    }


def _acknowledge(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.acknowledge_case(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _investigate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.investigate_case(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _resolve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.resolve_case(
            store,
            args.actor,
            args.ref,
            resolution=args.resolution,
            goodwill_cents=parse_money_cents(args.goodwill) if args.goodwill else 0,
            goodwill_method=args.method or "",
            on=optional_on(args),
        )
    }


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.close_case(
            store,
            args.actor,
            args.ref,
            satisfaction=args.satisfaction,
            on=optional_on(args),
        )
    }


def _reopen(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.reopen_case(
            store, args.actor, args.ref, reason=args.reason, on=optional_on(args)
        )
    }


def _escalate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "case": feedback.escalate_case(
            store, args.actor, args.ref, severity=args.severity, on=optional_on(args)
        )
    }


def _overdue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feedback.overdue_cases(store, on=parse_date(args.on))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return feedback.feedback_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("feedback", help="passenger feedback and complaints")
    sub = cmd.add_subparsers(dest="feedback_command", required=True)

    add = sub.add_parser("add", help="record a complaint, compliment or suggestion")
    add.add_argument("--kind", choices=feedback.KINDS, required=True)
    add.add_argument("--category", choices=feedback.CATEGORIES, required=True)
    add.add_argument("--reporter", required=True)
    add.add_argument("--subject", required=True)
    add.add_argument("--details", required=True)
    add.add_argument("--severity", choices=feedback.SEVERITIES, default="normal")
    add.add_argument("--channel", choices=feedback.CHANNELS, default="email")
    add.add_argument("--contact", help="required for a complaint")
    add.add_argument("--booking", help="booking reference it hangs off")
    add.add_argument("--service", help="service code it is about")
    add.add_argument("--station", help="station code it is about")
    add.add_argument("--incident", help="incident code it relates to")
    add.add_argument("--on", help="date received")
    add.set_defaults(handler=_add)

    listing = sub.add_parser("list", help="list feedback cases")
    listing.add_argument("--status", choices=feedback.STATUSES)
    listing.add_argument("--kind", choices=feedback.KINDS)
    listing.add_argument("--category", choices=feedback.CATEGORIES)
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one case")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    assign = sub.add_parser("assign", help="give a case an owner")
    assign.add_argument("ref")
    assign.add_argument("--person", required=True, help="person code")
    assign.set_defaults(handler=_assign)

    for name, handler, help_text in (
        ("acknowledge", _acknowledge, "tell the reporter it is in hand"),
        ("investigate", _investigate, "start investigating (needs an owner)"),
    ):
        action = sub.add_parser(name, help=help_text)
        action.add_argument("ref")
        action.add_argument("--on")
        action.set_defaults(handler=handler)

    resolve = sub.add_parser("resolve", help="resolve with an answer")
    resolve.add_argument("ref")
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--goodwill", help="goodwill amount, e.g. 10.00")
    resolve.add_argument("--method", choices=feedback.GOODWILL_METHODS)
    resolve.add_argument("--on")
    resolve.set_defaults(handler=_resolve)

    close = sub.add_parser("close", help="close a resolved case")
    close.add_argument("ref")
    close.add_argument("--satisfaction", type=int, help="1-5, when given")
    close.add_argument("--on")
    close.set_defaults(handler=_close)

    reopen = sub.add_parser("reopen", help="reporter disputes the resolution")
    reopen.add_argument("ref")
    reopen.add_argument("--reason", required=True)
    reopen.add_argument("--on")
    reopen.set_defaults(handler=_reopen)

    escalate = sub.add_parser("escalate", help="raise severity and tighten clocks")
    escalate.add_argument("ref")
    escalate.add_argument("--severity", choices=feedback.SEVERITIES, required=True)
    escalate.add_argument("--on")
    escalate.set_defaults(handler=_escalate)

    overdue = sub.add_parser("overdue", help="cases past their promise")
    overdue.add_argument("--on", required=True)
    overdue.set_defaults(handler=_overdue)

    report = sub.add_parser("report", help="promise-keeping report")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
