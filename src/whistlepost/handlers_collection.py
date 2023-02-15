"""CLI handlers for the museum collection."""

from __future__ import annotations

import argparse
from typing import Any

from . import collection
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _accession(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.accession(
        store,
        args.actor,
        accession_no=args.accession_no,
        name=args.name,
        kind=args.kind,
        acquired_on=parse_date(args.acquired),
        ownership=args.ownership,
        owner_name=args.owner or "",
        station_ref=args.station,
        condition=args.condition,
        insured_value_cents=(
            parse_money_cents(args.insured_value) if args.insured_value else 0
        ),
        on_display=args.on_display,
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = collection.list_artefacts(
        store, status=args.status, kind=args.kind, on=_on(args)
    )
    return {"artefacts": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.show_artefact(store, args.artefact, on=_on(args))


def _move(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.move_artefact(
        store,
        args.actor,
        args.artefact,
        to_status=args.to,
        station_ref=args.station,
        reason=args.reason or "",
    )


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.record_check(
        store,
        args.actor,
        artefact_ref=args.artefact,
        checked_on=parse_date(args.on),
        condition=args.condition,
        notes=args.notes or "",
    )


def _loan_agree(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.agree_loan(
        store,
        args.actor,
        artefact_ref=args.artefact,
        borrower=args.borrower,
        purpose=args.purpose,
        from_on=parse_date(args.from_date),
        due_back_on=parse_date(args.due_back),
        fee_cents=parse_money_cents(args.fee) if args.fee else 0,
        customer_ref=args.customer,
    )


def _loan_dispatch(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.dispatch_loan(
        store, args.actor, args.loan, on=parse_date(args.on)
    )


def _loan_return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.return_loan(
        store,
        args.actor,
        args.loan,
        on=parse_date(args.on),
        condition_in=args.condition,
    )


def _loan_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.cancel_loan(store, args.actor, args.loan, on=parse_date(args.on))


def _loans(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = collection.list_loans(store, on=_on(args), overdue_only=args.overdue)
    return {"loans": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.collection_due(store, on=_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return collection.collection_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("collection", help="museum artefacts and loans")
    sub = cmd.add_subparsers(dest="collection_command", required=True)

    accession = sub.add_parser("accession", help="accession an artefact")
    accession.add_argument("accession_no")
    accession.add_argument("--name", required=True)
    accession.add_argument("--kind", choices=collection.KINDS, required=True)
    accession.add_argument("--acquired", required=True)
    accession.add_argument(
        "--ownership", choices=collection.OWNERSHIPS, default="owned"
    )
    accession.add_argument("--owner", help="required when loaned in")
    accession.add_argument("--station")
    accession.add_argument("--condition", choices=collection.CONDITIONS, default="good")
    accession.add_argument("--insured-value", help="money, e.g. 2500")
    accession.add_argument("--on-display", action="store_true")
    accession.set_defaults(handler=_accession)

    listing = sub.add_parser("list", help="the accession book")
    listing.add_argument("--status", choices=collection.STATUSES)
    listing.add_argument("--kind", choices=collection.KINDS)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one artefact")
    show.add_argument("artefact")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    move = sub.add_parser("move", help="display, store, return, deaccession")
    move.add_argument("artefact")
    move.add_argument(
        "--to",
        choices=(
            "on_display",
            "in_store",
            "returned_to_owner",
            "deaccessioned",
            "lost",
        ),
        required=True,
    )
    move.add_argument("--station")
    move.add_argument("--reason", help="required when deaccessioning")
    move.set_defaults(handler=_move)

    check = sub.add_parser("check", help="record a condition check")
    check.add_argument("artefact")
    check.add_argument("--on", required=True)
    check.add_argument("--condition", choices=collection.CONDITIONS, required=True)
    check.add_argument("--notes")
    check.set_defaults(handler=_check)

    loan = sub.add_parser("loan", help="agree a loan out")
    loan.add_argument("artefact")
    loan.add_argument("--borrower", required=True)
    loan.add_argument("--purpose", required=True)
    loan.add_argument("--from", dest="from_date", required=True)
    loan.add_argument("--due-back", required=True)
    loan.add_argument("--fee", help="money, invoiced at dispatch")
    loan.add_argument("--customer")
    loan.set_defaults(handler=_loan_agree)

    dispatch = sub.add_parser("dispatch", help="send a loan out")
    dispatch.add_argument("loan")
    dispatch.add_argument("--on", required=True)
    dispatch.set_defaults(handler=_loan_dispatch)

    ret = sub.add_parser("return", help="take a loan back")
    ret.add_argument("loan")
    ret.add_argument("--on", required=True)
    ret.add_argument("--condition", choices=collection.CONDITIONS, required=True)
    ret.set_defaults(handler=_loan_return)

    cancel = sub.add_parser("cancel", help="cancel an agreed loan")
    cancel.add_argument("loan")
    cancel.add_argument("--on", required=True)
    cancel.set_defaults(handler=_loan_cancel)

    loans = sub.add_parser("loans", help="the loans book")
    loans.add_argument("--on")
    loans.add_argument("--overdue", action="store_true")
    loans.set_defaults(handler=_loans)

    due = sub.add_parser("due", help="overdue loans and checks due")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="holdings, values and loan fees")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
