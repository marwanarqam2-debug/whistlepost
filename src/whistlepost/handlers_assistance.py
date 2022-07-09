"""CLI handlers for station access and passenger assistance."""

from __future__ import annotations

import argparse
from typing import Any

from . import assistance
from .store import Store
from .values import parse_date, parse_time_minutes


def _profile_set(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "access": assistance.set_station_access(
            store,
            args.actor,
            args.station,
            step_free=args.step_free,
            boarding_ramp=args.ramp,
            accessible_toilet=args.toilet,
            hearing_loop=args.hearing_loop,
            staffed_from_min=(
                parse_time_minutes(args.staffed_from) if args.staffed_from else None
            ),
            staffed_to_min=(
                parse_time_minutes(args.staffed_to) if args.staffed_to else None
            ),
            notes=args.notes or "",
        )
    }


def _profile_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"access": assistance.list_station_access(store)}


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return assistance.check_request(
        store,
        booking_ref=args.booking,
        board_station=args.board,
        alight_station=args.alight,
        need=args.need,
        wheelchair_spaces=args.spaces,
        assigned_ref=args.assigned,
    )


def _request(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "request": assistance.request_assistance(
            store,
            args.actor,
            booking_ref=args.booking,
            passenger_name=args.passenger,
            board_station=args.board,
            alight_station=args.alight,
            need=args.need,
            wheelchair_spaces=args.spaces,
            companions=args.companions,
            meet_minutes_before=args.meet_minutes,
            assigned_ref=args.assigned,
            requested_on=parse_date(args.on) if args.on else None,
            notes=args.notes or "",
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "requests": assistance.list_requests(
            store,
            status=args.status,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"request": assistance.show_request(store, args.ref)}


def _assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "request": assistance.assign_request(store, args.actor, args.ref, args.person)
    }


def _confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "request": assistance.decide_request(
            store,
            args.actor,
            args.ref,
            confirm=True,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _decline(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "request": assistance.decide_request(
            store,
            args.actor,
            args.ref,
            confirm=False,
            reason=args.reason,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _close(outcome: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return {
            "request": assistance.close_request(
                store,
                args.actor,
                args.ref,
                outcome=outcome,
                on=parse_date(args.on) if args.on else None,
            )
        }

    return handler


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return assistance.due_requests(store, on=parse_date(args.on))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return assistance.assistance_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("assist", help="passenger assistance")
    sub = cmd.add_subparsers(dest="assist_command", required=True)

    profile = sub.add_parser("profile", help="set a station access profile")
    profile.add_argument("station")
    profile.add_argument("--step-free", action="store_true")
    profile.add_argument("--ramp", action="store_true")
    profile.add_argument("--toilet", action="store_true")
    profile.add_argument("--hearing-loop", action="store_true")
    profile.add_argument("--staffed-from", help="HH:MM")
    profile.add_argument("--staffed-to", help="HH:MM")
    profile.add_argument("--notes")
    profile.set_defaults(handler=_profile_set)

    profiles = sub.add_parser("profiles", help="list station access profiles")
    profiles.set_defaults(handler=_profile_list)

    check = sub.add_parser("check", help="quote whether help can be confirmed")
    check.add_argument("--booking", required=True)
    check.add_argument("--board", required=True)
    check.add_argument("--alight", required=True)
    check.add_argument("--need", choices=assistance.NEEDS, required=True)
    check.add_argument("--spaces", type=int, default=0)
    check.add_argument("--assigned", help="person code")
    check.set_defaults(handler=_check)

    request = sub.add_parser("request", help="request assistance on a booking")
    request.add_argument("--booking", required=True)
    request.add_argument("--passenger", required=True)
    request.add_argument("--board", required=True)
    request.add_argument("--alight", required=True)
    request.add_argument("--need", choices=assistance.NEEDS, required=True)
    request.add_argument("--spaces", type=int, default=0)
    request.add_argument("--companions", type=int, default=0)
    request.add_argument("--meet-minutes", type=int, default=20)
    request.add_argument("--assigned", help="person code")
    request.add_argument("--on", help="requested date")
    request.add_argument("--notes")
    request.set_defaults(handler=_request)

    listing = sub.add_parser("list", help="list assistance requests")
    listing.add_argument("--status", choices=assistance.STATUSES)
    listing.add_argument("--on", help="travel date")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one request")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    assign = sub.add_parser("assign", help="name who meets the train")
    assign.add_argument("ref")
    assign.add_argument("person")
    assign.set_defaults(handler=_assign)

    confirm = sub.add_parser("confirm", help="confirm after checking promises")
    confirm.add_argument("ref")
    confirm.add_argument("--on")
    confirm.set_defaults(handler=_confirm)

    decline = sub.add_parser("decline", help="decline with a reason")
    decline.add_argument("ref")
    decline.add_argument("--reason", required=True)
    decline.add_argument("--on")
    decline.set_defaults(handler=_decline)

    for name, outcome, help_text in (
        ("complete", "completed", "help was given"),
        ("no-show", "no_show", "passenger did not travel"),
        ("cancel", "cancelled", "cancel the request"),
    ):
        close = sub.add_parser(name, help=help_text)
        close.add_argument("ref")
        close.add_argument("--on")
        close.set_defaults(handler=_close(outcome))

    due = sub.add_parser("due", help="coordinator list for a travel day")
    due.add_argument("--on", required=True)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="requests by need and outcome")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
