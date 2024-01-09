"""CLI handlers for group bookings."""

from __future__ import annotations

import argparse
from typing import Any

from . import groups
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _lines(specs: list[str]) -> list[tuple[str, int]]:
    lines: list[tuple[str, int]] = []
    for spec in specs:
        fare, sep, qty = spec.rpartition(":")
        if not sep or not fare or not qty.isdigit():
            raise ValidationError(f"line must be FARE:QTY: {spec!r}")
        lines.append((fare, int(qty)))
    return lines


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "group": groups.create_group(
            store,
            args.actor,
            customer=args.customer,
            service_ref=args.service,
            lines=_lines(args.line),
            organiser=args.organiser or "",
            reserved_vehicle=args.vehicle,
            notes=args.notes or "",
            service_date=parse_date(args.service_date) if args.service_date else None,
            on=optional_on(args),
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "groups": groups.list_groups(
            store,
            status=args.status,
            service_ref=args.service,
            service_date=parse_date(args.service_date) if args.service_date else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"group": groups.show_group(store, args.ref)}


def _amend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "group": groups.amend_group(
            store, args.actor, args.ref, lines=_lines(args.line)
        )
    }


def _deposit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "group": groups.request_deposit(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "group": groups.confirm_group(store, args.actor, args.ref, on=optional_on(args))
    }


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "group": groups.complete_group(
            store, args.actor, args.ref, on=optional_on(args)
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "group": groups.cancel_group(
            store, args.actor, args.ref, on=optional_on(args), reason=args.reason or ""
        )
    }


def _sweep(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"expired": groups.expire_holds(store, args.actor, on=optional_on(args))}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "groups": groups.group_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("group", help="group bookings")
    sub = cmd.add_subparsers(dest="group_command", required=True)

    create = sub.add_parser("create", help="place a provisional group hold")
    create.add_argument("customer")
    create.add_argument("service")
    create.add_argument(
        "--line", action="append", required=True, help="FARE:QTY, repeatable"
    )
    create.add_argument("--organiser")
    create.add_argument("--vehicle", help="reserve this carriage")
    create.add_argument("--notes")
    create.add_argument("--service-date")
    create.add_argument("--on", help="today, for hold expiry")
    create.set_defaults(handler=_create)

    listing = sub.add_parser("list", help="list group bookings")
    listing.add_argument("--status", choices=groups.GROUP_STATUSES)
    listing.add_argument("--service")
    listing.add_argument("--service-date")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one group with its invoices")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    amend = sub.add_parser("amend", help="replace fare lines on a provisional hold")
    amend.add_argument("ref")
    amend.add_argument("--line", action="append", required=True, help="FARE:QTY")
    amend.set_defaults(handler=_amend)

    for name, handler, help_text in (
        ("deposit", _deposit, "invoice the 25% deposit"),
        ("confirm", _confirm, "confirm once the deposit is paid"),
        ("complete", _complete, "complete after travel, balance settled"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("ref")
        parser.add_argument("--on")
        parser.set_defaults(handler=handler)

    cancel = sub.add_parser("cancel", help="cancel with notice-tier fee")
    cancel.add_argument("ref")
    cancel.add_argument("--on")
    cancel.add_argument("--reason")
    cancel.set_defaults(handler=_cancel)

    sweep = sub.add_parser("sweep", help="expire provisional holds past expiry")
    sweep.add_argument("--on")
    sweep.set_defaults(handler=_sweep)

    report = sub.add_parser("report", help="group summary over a range")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
