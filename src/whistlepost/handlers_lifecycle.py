"""CLI handlers for locomotive lifecycle cost and overhaul funds."""

from __future__ import annotations

import argparse
from typing import Any

from . import lifecycle
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _fund_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifecycle.create_fund(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        target_cents=parse_money_cents(args.target),
        cycle_start_on=parse_date(args.from_date),
        interval_months=args.months,
    )


def _fund_contribute(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifecycle.contribute(
        store,
        args.actor,
        args.fund,
        amount_cents=parse_money_cents(args.amount),
        on=optional_on(args),
        note=args.note or "",
    )


def _fund_release(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifecycle.release(
        store,
        args.actor,
        args.fund,
        amount_cents=parse_money_cents(args.amount),
        project_ref=args.project,
        on=optional_on(args),
        note=args.note or "",
    )


def _fund_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifecycle.close_fund(
        store, args.actor, args.fund, on=optional_on(args), reason=args.reason
    )


def _fund_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = lifecycle.list_funds(store, status=args.status, on=optional_on(args))
    return {"funds": rows, "count": len(rows)}


def _fund_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifecycle.show_fund(store, args.fund, on=optional_on(args))


def _cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifecycle.locomotive_cost(
        store,
        args.locomotive,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifecycle.lifecycle_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        on=optional_on(args),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "lifecycle", help="locomotive lifecycle cost and overhaul funds"
    )
    sub = cmd.add_subparsers(dest="lifecycle_command", required=True)

    fund = sub.add_parser("fund", help="overhaul sinking funds")
    fund_sub = fund.add_subparsers(dest="fund_command", required=True)
    add = fund_sub.add_parser("add", help="start a fund cycle")
    add.add_argument("locomotive")
    add.add_argument("--target", required=True, help="target amount, e.g. 85000.00")
    add.add_argument("--from", dest="from_date", required=True)
    add.add_argument("--months", type=int, required=True)
    add.set_defaults(handler=_fund_add)
    contribute = fund_sub.add_parser("contribute", help="pay money into a fund")
    contribute.add_argument("fund")
    contribute.add_argument("--amount", required=True)
    contribute.add_argument("--on")
    contribute.add_argument("--note")
    contribute.set_defaults(handler=_fund_contribute)
    release = fund_sub.add_parser(
        "release", help="pay fund money against overhaul project spend"
    )
    release.add_argument("fund")
    release.add_argument("--amount", required=True)
    release.add_argument("--project", required=True)
    release.add_argument("--on")
    release.add_argument("--note")
    release.set_defaults(handler=_fund_release)
    close = fund_sub.add_parser("close", help="close a zero-balance fund")
    close.add_argument("fund")
    close.add_argument("--reason", required=True)
    close.add_argument("--on")
    close.set_defaults(handler=_fund_close)
    listing = fund_sub.add_parser("list", help="funds on the book")
    listing.add_argument("--status", choices=lifecycle.FUND_STATUSES)
    listing.add_argument("--on")
    listing.set_defaults(handler=_fund_list)
    show = fund_sub.add_parser("show", help="one fund, pace and movements")
    show.add_argument("fund")
    show.add_argument("--on")
    show.set_defaults(handler=_fund_show)

    cost = sub.add_parser("cost", help="one locomotive's period cost")
    cost.add_argument("locomotive")
    cost.add_argument("--from", dest="from_date", required=True)
    cost.add_argument("--to", dest="to_date", required=True)
    cost.set_defaults(handler=_cost)

    report = sub.add_parser("report", help="fleet cost league table and fund pace")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.add_argument("--on")
    report.set_defaults(handler=_report)
