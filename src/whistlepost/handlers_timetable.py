"""CLI handlers for seasonal timetable patterns."""

from __future__ import annotations

import argparse
from typing import Any

from . import timetable
from .store import Store
from .values import parse_date, parse_time_minutes


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pattern": timetable.create_pattern(
            store,
            args.actor,
            code=args.code,
            name=args.name,
            formation_ref=args.formation,
            from_station=args.from_station,
            to_station=args.to_station,
            depart_min=parse_time_minutes(args.depart),
            arrive_min=parse_time_minutes(args.arrive),
            weekdays_mask=timetable.parse_weekdays(args.weekdays),
            season_start=parse_date(args.season_start),
            season_end=parse_date(args.season_end),
            kind=args.kind,
            notes=args.notes or "",
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"patterns": timetable.list_patterns(store, status=args.status)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"pattern": timetable.show_pattern(store, args.ref)}


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "pattern": timetable.set_pattern_status(
            store, args.actor, args.ref, args.status
        )
    }


def _exception_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return timetable.add_exception(
        store,
        args.actor,
        args.ref,
        on=parse_date(args.on),
        kind=args.kind,
        depart_min=parse_time_minutes(args.depart) if args.depart else None,
        arrive_min=parse_time_minutes(args.arrive) if args.arrive else None,
        reason=args.reason or "",
    )


def _exception_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"exceptions": timetable.list_exceptions(store, args.ref)}


def _exception_remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return timetable.remove_exception(
        store, args.actor, args.ref, on=parse_date(args.on)
    )


def _preview(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return timetable.preview_pattern(
        store,
        args.ref,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def _generate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return timetable.generate_services(
        store,
        args.actor,
        args.ref,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return timetable.pattern_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("pattern", help="seasonal timetable patterns")
    sub = cmd.add_subparsers(dest="pattern_command", required=True)

    create = sub.add_parser("create", help="create a draft pattern")
    create.add_argument("code", help="becomes the service code each day")
    create.add_argument("--name", required=True)
    create.add_argument("--formation", required=True)
    create.add_argument("--from", dest="from_station", required=True)
    create.add_argument("--to", dest="to_station", required=True)
    create.add_argument("--depart", required=True, help="HH:MM")
    create.add_argument("--arrive", required=True, help="HH:MM")
    create.add_argument(
        "--weekdays",
        required=True,
        help="sat,sun or daily/weekdays/weekend",
    )
    create.add_argument("--season-start", required=True)
    create.add_argument("--season-end", required=True)
    create.add_argument("--kind", default="timetabled")
    create.add_argument("--notes")
    create.set_defaults(handler=_create)

    listing = sub.add_parser("list", help="list patterns")
    listing.add_argument("--status")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one pattern")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    status = sub.add_parser("status", help="draft/active/suspended/retired")
    status.add_argument("ref")
    status.add_argument("status")
    status.set_defaults(handler=_status)

    exc_add = sub.add_parser("exception-add", help="cancel or retime one date")
    exc_add.add_argument("ref")
    exc_add.add_argument("--on", required=True)
    exc_add.add_argument("--kind", choices=timetable.EXCEPTION_KINDS, required=True)
    exc_add.add_argument("--depart", help="HH:MM, retimed only")
    exc_add.add_argument("--arrive", help="HH:MM, retimed only")
    exc_add.add_argument("--reason")
    exc_add.set_defaults(handler=_exception_add)

    exc_list = sub.add_parser("exception-list", help="list a pattern's exceptions")
    exc_list.add_argument("ref")
    exc_list.set_defaults(handler=_exception_list)

    exc_remove = sub.add_parser("exception-remove", help="drop one exception")
    exc_remove.add_argument("ref")
    exc_remove.add_argument("--on", required=True)
    exc_remove.set_defaults(handler=_exception_remove)

    preview = sub.add_parser("preview", help="dry-run dates and conflicts")
    preview.add_argument("ref")
    preview.add_argument("--from", dest="from_date", required=True)
    preview.add_argument("--to", dest="to_date", required=True)
    preview.set_defaults(handler=_preview)

    generate = sub.add_parser("generate", help="create services in a window")
    generate.add_argument("ref")
    generate.add_argument("--from", dest="from_date", required=True)
    generate.add_argument("--to", dest="to_date", required=True)
    generate.set_defaults(handler=_generate)

    report = sub.add_parser("report", help="generation outcomes by pattern")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
