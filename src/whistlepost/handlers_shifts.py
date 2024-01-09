"""CLI handlers for volunteer duty shifts."""

from __future__ import annotations

import argparse
from typing import Any

from . import shifts, timetable
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_time_minutes


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return shifts.create_shift(
        store,
        args.actor,
        role=args.role,
        shift_date=parse_date(args.on),
        start_min=parse_time_minutes(args.start),
        end_min=parse_time_minutes(args.end),
        station_ref=args.station,
        needed_count=args.needed,
        notes=args.notes or "",
        repeat_weekdays_mask=(
            timetable.parse_weekdays(args.repeat_weekdays)
            if args.repeat_weekdays
            else None
        ),
        repeat_until=parse_date(args.repeat_until) if args.repeat_until else None,
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "shifts": shifts.list_shifts(
            store,
            from_date=parse_date(args.from_date) if args.from_date else None,
            to_date=parse_date(args.to_date) if args.to_date else None,
            role=args.role,
            station_ref=args.station,
            status=args.status,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"shift": shifts.show_shift(store, args.ref)}


def _signup(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"shift": shifts.sign_up(store, args.actor, args.ref, args.person)}


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"shift": shifts.withdraw(store, args.actor, args.ref, args.person)}


def _no_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"shift": shifts.mark_no_show(store, args.actor, args.ref, args.person)}


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "shift": shifts.complete_shift(
            store,
            args.actor,
            args.ref,
            on=optional_on(args),
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "shift": shifts.cancel_shift(
            store, args.actor, args.ref, reason=args.reason or ""
        )
    }


def _understaffed(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return shifts.understaffed(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return shifts.hours_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("shift", help="volunteer duty shifts")
    sub = cmd.add_subparsers(dest="shift_command", required=True)

    create = sub.add_parser("create", help="create a shift or weekday series")
    create.add_argument("--role", choices=shifts.SHIFT_ROLES, required=True)
    create.add_argument("--on", required=True, help="first shift date")
    create.add_argument("--start", required=True, help="HH:MM")
    create.add_argument("--end", required=True, help="HH:MM")
    create.add_argument("--station", help="required except lineside")
    create.add_argument("--needed", type=int, default=1)
    create.add_argument("--notes")
    create.add_argument("--repeat-weekdays", help="e.g. sat,sun")
    create.add_argument("--repeat-until")
    create.set_defaults(handler=_create)

    listing = sub.add_parser("list", help="list shifts")
    listing.add_argument("--from", dest="from_date")
    listing.add_argument("--to", dest="to_date")
    listing.add_argument("--role")
    listing.add_argument("--station")
    listing.add_argument("--status")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one shift")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    for name, handler, help_text in (
        ("signup", _signup, "sign a person up (waitlists when full)"),
        ("withdraw", _withdraw, "withdraw, promoting the waitlist"),
        ("no-show", _no_show, "mark a signed-up person absent"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("ref")
        parser.add_argument("person")
        parser.set_defaults(handler=handler)

    complete = sub.add_parser("complete", help="credit hours to those who came")
    complete.add_argument("ref")
    complete.add_argument("--on", help="completion date, default today")
    complete.set_defaults(handler=_complete)

    cancel = sub.add_parser("cancel", help="cancel a shift, releasing everyone")
    cancel.add_argument("ref")
    cancel.add_argument("--reason")
    cancel.set_defaults(handler=_cancel)

    understaffed = sub.add_parser("understaffed", help="shifts short of people")
    understaffed.add_argument("--from", dest="from_date", required=True)
    understaffed.add_argument("--to", dest="to_date", required=True)
    understaffed.set_defaults(handler=_understaffed)

    report = sub.add_parser("report", help="completed hours by person/role")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
