"""CLI handlers for rule book amendments."""

from __future__ import annotations

import argparse
from typing import Any

from . import rulebook
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rulebook.create_amendment(
        store,
        args.actor,
        title=args.title,
        section=args.section,
        summary=args.summary,
        roles=args.role or [],
        supersedes_ref=args.supersedes,
        on=optional_on(args),
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rulebook.issue_amendment(
        store,
        args.actor,
        args.amendment,
        effective_on=parse_date(args.effective),
        on=optional_on(args),
    )


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rulebook.withdraw_amendment(
        store, args.actor, args.amendment, on=optional_on(args)
    )


def _ack(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rulebook.acknowledge(
        store,
        args.actor,
        args.amendment,
        person_ref=args.person,
        method=args.method,
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = rulebook.list_amendments(store, status=args.status, on=optional_on(args))
    return {"amendments": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rulebook.show_amendment(store, args.amendment, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rulebook.rulebook_report(
        store, on=optional_on(args), soon_days=args.soon_days
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "rulebook", help="rule book amendments and acknowledgements"
    )
    sub = cmd.add_subparsers(dest="rulebook_command", required=True)

    amendment = sub.add_parser("amendment", help="amendments")
    amendment_sub = amendment.add_subparsers(dest="amendment_command", required=True)
    add = amendment_sub.add_parser("add", help="draft an amendment")
    add.add_argument("title")
    add.add_argument("--section", required=True)
    add.add_argument("--summary", required=True)
    add.add_argument("--role", action="append", choices=rulebook.ROLES)
    add.add_argument("--supersedes")
    add.add_argument("--on")
    add.set_defaults(handler=_add)
    issue = amendment_sub.add_parser("issue", help="issue a drafted amendment")
    issue.add_argument("amendment")
    issue.add_argument("--effective", required=True)
    issue.add_argument("--on")
    issue.set_defaults(handler=_issue)
    withdraw = amendment_sub.add_parser(
        "withdraw", help="withdraw an unacknowledged amendment"
    )
    withdraw.add_argument("amendment")
    withdraw.add_argument("--on")
    withdraw.set_defaults(handler=_withdraw)
    listing = amendment_sub.add_parser("list", help="amendments on the book")
    listing.add_argument("--status", choices=tuple(rulebook.AMENDMENT_STATUSES))
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)
    show = amendment_sub.add_parser("show", help="one amendment in full")
    show.add_argument("amendment")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    ack = sub.add_parser("ack", help="record a bound person's acknowledgement")
    ack.add_argument("amendment")
    ack.add_argument("--person", required=True)
    ack.add_argument("--method", choices=rulebook.ACK_METHODS, default="signed")
    ack.add_argument("--on")
    ack.set_defaults(handler=_ack)

    report = sub.add_parser("report", help="in-force gaps and imminent effective dates")
    report.add_argument("--on")
    report.add_argument("--soon-days", type=int, default=rulebook.DEFAULT_SOON_DAYS)
    report.set_defaults(handler=_report)
