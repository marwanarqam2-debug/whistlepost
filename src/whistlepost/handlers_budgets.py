"""CLI handlers for annual budgets."""

from __future__ import annotations

import argparse
from typing import Any

from . import budgets
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.create_budget(
        store,
        args.actor,
        title=args.title,
        period_from=parse_date(args.from_date),
        period_to=parse_date(args.to_date),
        reserve_cents=(parse_money_cents(args.reserve) if args.reserve else 0),
    )


def _line(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.add_line(
        store,
        args.actor,
        args.budget,
        cost_centre=args.centre,
        kind=args.kind,
        name=args.name,
        planned_cents=parse_money_cents(args.planned),
    )


def _approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.approve_budget(
        store,
        args.actor,
        args.budget,
        approver_ref=args.approver,
        on=optional_on(args),
    )


def _entry(kind: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return budgets.add_entry(
            store,
            args.actor,
            args.budget,
            args.line,
            kind=kind,
            entry_on=parse_date(args.on),
            description=args.description,
            amount_cents=parse_money_cents(args.amount),
            reference=args.reference or "",
        )

    return handler


def _settle(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.settle_commitment(
        store,
        args.actor,
        args.budget,
        args.entry,
        actual_cents=parse_money_cents(args.amount),
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.cancel_commitment(
        store, args.actor, args.budget, args.entry, note=args.note
    )


def _revise(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.revise_line(
        store,
        args.actor,
        args.budget,
        args.line,
        planned_cents=parse_money_cents(args.planned),
        reason=args.reason,
        on=optional_on(args),
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.close_budget(store, args.actor, args.budget, note=args.note or "")


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.show(store, args.budget, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = budgets.list_budgets(store, status=args.status, on=optional_on(args))
    return {"budgets": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return budgets.variance_report(store, args.budget, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("budget", help="annual budgets")
    sub = cmd.add_subparsers(dest="budget_command", required=True)

    create = sub.add_parser("create", help="create a draft budget")
    create.add_argument("title")
    create.add_argument("--from", dest="from_date", required=True)
    create.add_argument("--to", dest="to_date", required=True)
    create.add_argument("--reserve")
    create.set_defaults(handler=_create)

    line = sub.add_parser("line", help="add a budget line")
    line.add_argument("budget")
    line.add_argument("name")
    line.add_argument("--centre", required=True)
    line.add_argument("--kind", required=True)
    line.add_argument("--planned", required=True)
    line.set_defaults(handler=_line)

    approve = sub.add_parser("approve", help="approve a draft budget")
    approve.add_argument("budget")
    approve.add_argument("--approver", required=True)
    approve.add_argument("--on")
    approve.set_defaults(handler=_approve)

    for name, kind, help_text in (
        ("commit", "commitment", "commit spend against a line"),
        ("spend", "actual", "record actual spend or a receipt"),
    ):
        entry = sub.add_parser(name, help=help_text)
        entry.add_argument("budget")
        entry.add_argument("line", type=int)
        entry.add_argument("description")
        entry.add_argument("--on", required=True)
        entry.add_argument("--amount", required=True)
        entry.add_argument("--reference")
        entry.set_defaults(handler=_entry(kind))

    settle = sub.add_parser("settle", help="settle an open commitment")
    settle.add_argument("budget")
    settle.add_argument("entry", type=int)
    settle.add_argument("--amount", required=True)
    settle.add_argument("--on")
    settle.set_defaults(handler=_settle)

    cancel = sub.add_parser("cancel-commitment", help="cancel an open commitment")
    cancel.add_argument("budget")
    cancel.add_argument("entry", type=int)
    cancel.add_argument("--note", required=True)
    cancel.set_defaults(handler=_cancel)

    revise = sub.add_parser("revise", help="revise a line, with a reason")
    revise.add_argument("budget")
    revise.add_argument("line", type=int)
    revise.add_argument("--planned", required=True)
    revise.add_argument("--reason", required=True)
    revise.add_argument("--on")
    revise.set_defaults(handler=_revise)

    close = sub.add_parser("close", help="close a budget")
    close.add_argument("budget")
    close.add_argument("--note")
    close.set_defaults(handler=_close)

    show = sub.add_parser("show", help="show one budget")
    show.add_argument("budget")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="list budgets")
    listing.add_argument("--status")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="variance report")
    report.add_argument("budget")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
