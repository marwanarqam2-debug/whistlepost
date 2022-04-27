"""CLI handlers for actual running and punctuality."""

from __future__ import annotations

import argparse
from typing import Any

from . import actuals
from .store import Store
from .values import parse_date, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "actual": actuals.record_actual(
            store,
            args.actor,
            args.service,
            on=_on(args),
            outcome=args.outcome,
            actual_depart_min=(
                parse_time_minutes(args.depart) if args.depart else None
            ),
            actual_arrive_min=(
                parse_time_minutes(args.arrive) if args.arrive else None
            ),
            reason_code=args.reason_code or "",
            notes=args.notes or "",
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"actual": actuals.show_actual(store, args.service, on=_on(args))}


def _amend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "actual": actuals.amend_actual(
            store,
            args.actor,
            args.service,
            on=_on(args),
            actual_depart_min=(
                parse_time_minutes(args.depart) if args.depart else None
            ),
            actual_arrive_min=(
                parse_time_minutes(args.arrive) if args.arrive else None
            ),
            reason=args.reason or "",
        )
    }


def _delay_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "actual": actuals.add_delay(
            store,
            args.actor,
            args.service,
            on=_on(args),
            minutes=args.minutes,
            cause_code=args.cause,
            station_ref=args.station,
            description=args.description or "",
        )
    }


def _delays(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"delays": actuals.list_delays(store, args.service, on=_on(args))}


def _missing(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actuals.missing_actuals(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actuals.punctuality_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("actual", help="actual running and delays")
    sub = cmd.add_subparsers(dest="actual_command", required=True)

    record = sub.add_parser("record", help="record what a service did")
    record.add_argument("service")
    record.add_argument("--on", help="service date, if the code repeats")
    record.add_argument("--outcome", choices=actuals.OUTCOMES, default="ran")
    record.add_argument("--depart", help="actual departure HH:MM")
    record.add_argument("--arrive", help="actual arrival HH:MM")
    record.add_argument("--reason-code", choices=actuals.CANCEL_REASONS)
    record.add_argument("--notes")
    record.set_defaults(handler=_record)

    show = sub.add_parser("show", help="show a service's actual")
    show.add_argument("service")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    amend = sub.add_parser("amend", help="correct recorded times")
    amend.add_argument("service")
    amend.add_argument("--on")
    amend.add_argument("--depart", help="corrected departure HH:MM")
    amend.add_argument("--arrive", help="corrected arrival HH:MM")
    amend.add_argument("--reason", required=True)
    amend.set_defaults(handler=_amend)

    delay = sub.add_parser("delay-add", help="attribute delay to a cause")
    delay.add_argument("service")
    delay.add_argument("--on")
    delay.add_argument("--minutes", type=int, required=True)
    delay.add_argument("--cause", choices=actuals.CAUSE_CODES, required=True)
    delay.add_argument("--station")
    delay.add_argument("--description")
    delay.set_defaults(handler=_delay_add)

    delays = sub.add_parser("delays", help="list a service's delay events")
    delays.add_argument("service")
    delays.add_argument("--on")
    delays.set_defaults(handler=_delays)

    missing = sub.add_parser(
        "missing", help="confirmed services with no actual recorded"
    )
    missing.add_argument("--from", dest="from_date", required=True)
    missing.add_argument("--to", dest="to_date", required=True)
    missing.set_defaults(handler=_missing)

    report = sub.add_parser("report", help="punctuality over a window")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
