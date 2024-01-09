"""CLI handlers for operating notices."""

from __future__ import annotations

import argparse
from typing import Any

from . import notices
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.create_notice(
        store,
        args.actor,
        title=args.title,
        body=args.body,
        valid_from=parse_date(args.valid_from),
        valid_to=parse_date(args.valid_to),
        category=args.category,
        severity=args.severity,
        section=args.section,
        station=args.station,
        roles=args.roles.split(",") if args.roles else None,
        supersedes=args.supersedes,
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.issue_notice(
        store, args.actor, notice_ref=args.notice, on=optional_on(args)
    )


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.withdraw_notice(
        store,
        args.actor,
        notice_ref=args.notice,
        reason=args.reason,
        on=optional_on(args),
    )


def _ack(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.acknowledge_notice(
        store,
        args.actor,
        notice_ref=args.notice,
        person_ref=args.person,
        on=optional_on(args),
    )


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.show_notice(store, args.notice, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = notices.list_notices(
        store,
        status=args.status,
        live_on=parse_date(args.live_on) if args.live_on else None,
        on=optional_on(args),
    )
    return {"notices": rows, "count": len(rows)}


def _outstanding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.outstanding_for_person(store, args.person, on=optional_on(args))


def _readiness(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.service_readiness(store, args.service, on=optional_on(args))


def _expire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.expire_notices(store, args.actor, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return notices.notice_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "notice", help="operating notices and crew acknowledgement"
    )
    sub = cmd.add_subparsers(dest="notice_command", required=True)

    create = sub.add_parser("create", help="draft an operating notice")
    create.add_argument("--title", required=True)
    create.add_argument("--body", required=True)
    create.add_argument("--from", dest="valid_from", required=True)
    create.add_argument("--to", dest="valid_to", required=True)
    create.add_argument("--category", default="general", choices=notices.CATEGORIES)
    create.add_argument("--severity", default="info", choices=notices.SEVERITIES)
    create.add_argument("--section")
    create.add_argument("--station")
    create.add_argument("--roles", help="comma separated; empty means all crew")
    create.add_argument("--supersedes")
    create.set_defaults(handler=_create)

    issue = sub.add_parser("issue", help="issue a drafted notice")
    issue.add_argument("notice")
    issue.add_argument("--on")
    issue.set_defaults(handler=_issue)

    withdraw = sub.add_parser("withdraw", help="withdraw a notice on record")
    withdraw.add_argument("notice")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--on")
    withdraw.set_defaults(handler=_withdraw)

    ack = sub.add_parser("ack", help="a crew member acknowledges a notice")
    ack.add_argument("notice")
    ack.add_argument("--person", required=True)
    ack.add_argument("--on")
    ack.set_defaults(handler=_ack)

    show = sub.add_parser("show", help="a notice, its acks and who is missing")
    show.add_argument("notice")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="notices, optionally live on a date")
    listing.add_argument("--status", choices=notices.STATUSES)
    listing.add_argument("--live-on")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    outstanding = sub.add_parser(
        "outstanding", help="live notices one person has not read"
    )
    outstanding.add_argument("person")
    outstanding.add_argument("--on")
    outstanding.set_defaults(handler=_outstanding)

    readiness = sub.add_parser(
        "readiness", help="rostered crew vs live notices for a service"
    )
    readiness.add_argument("service")
    readiness.add_argument("--on", help="service date when the code repeats")
    readiness.set_defaults(handler=_readiness)

    expire = sub.add_parser("expire", help="expire issued notices past validity")
    expire.add_argument("--on")
    expire.set_defaults(handler=_expire)

    report = sub.add_parser("report", help="notices and acknowledgement pace")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
