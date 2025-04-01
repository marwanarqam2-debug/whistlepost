"""CLI handlers for period uniform issue."""

from __future__ import annotations

import argparse
from typing import Any

from . import uniforms
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.add_garment(
        store,
        args.actor,
        kind=args.kind,
        size=args.size,
        replacement_cost_cents=parse_money_cents(args.replacement),
        deposit_cents=(
            parse_money_cents(args.deposit) if args.deposit is not None else None
        ),
        cleaning_cost_cents=(
            parse_money_cents(args.cleaning) if args.cleaning is not None else 0
        ),
        cleaning_days=args.cleaning_days,
        stock_qty=args.stock,
        grade=args.grade,
        reorder_level=args.reorder,
        description=args.description or "",
        on=optional_on(args),
    )


def _receive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.receive_stock(
        store, args.actor, args.garment, quantity=args.quantity, on=optional_on(args)
    )


def _retire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.retire_garment(
        store, args.actor, args.garment, on=optional_on(args)
    )


def _write_off(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.write_off(
        store,
        args.actor,
        args.garment,
        quantity=args.quantity,
        reason=args.reason,
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = uniforms.list_garments(
        store,
        kind=args.kind,
        status=args.status,
        low_only=args.low,
        on=optional_on(args),
    )
    return {"garments": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.show_garment(store, args.garment, on=optional_on(args))


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.issue(
        store,
        args.actor,
        args.garment,
        args.person,
        due_back_on=parse_date(args.due_back) if args.due_back else None,
        note=args.note or "",
        on=optional_on(args),
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.pay(
        store,
        args.actor,
        args.issue,
        amount_cents=parse_money_cents(args.amount),
        method=args.method,
        on=optional_on(args),
    )


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.return_issue(
        store,
        args.actor,
        args.issue,
        condition=args.condition,
        charge_cents=(
            parse_money_cents(args.charge) if args.charge is not None else None
        ),
        beyond_repair=args.beyond_repair,
        on=optional_on(args),
    )


def _exchange(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.exchange(
        store,
        args.actor,
        args.issue,
        args.garment,
        condition=args.condition,
        charge_cents=(
            parse_money_cents(args.charge) if args.charge is not None else None
        ),
        on=optional_on(args),
    )


def _issues(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = uniforms.list_issues(
        store,
        person_ref=args.person,
        garment_ref=args.garment,
        status=args.status,
        overdue_only=args.overdue,
        on=optional_on(args),
    )
    return {"issues": rows, "count": len(rows)}


def _show_issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.show_issue(store, args.issue, on=optional_on(args))


def _laundry_send(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.send_laundry(store, args.actor, args.garment, on=optional_on(args))


def _laundry(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = uniforms.list_laundry(store, status=args.status, on=optional_on(args))
    return {"laundry": rows, "count": len(rows)}


def _collect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.collect_laundry(
        store, args.actor, args.laundry, on=optional_on(args)
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return uniforms.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("uniform", help="period uniform issue")
    sub = cmd.add_subparsers(dest="uniform_command", required=True)

    add = sub.add_parser("add", help="catalogue a garment kind and size")
    add.add_argument("--kind", choices=uniforms.KINDS, required=True)
    add.add_argument("--size", required=True, help="e.g. 42R, M, OS")
    add.add_argument("--replacement", required=True, help="dollars e.g. 120")
    add.add_argument("--deposit", help="dollars; default half the replacement")
    add.add_argument("--cleaning", help="laundry cost, dollars")
    add.add_argument("--cleaning-days", type=int, default=3)
    add.add_argument("--stock", type=int, default=0)
    add.add_argument("--grade", choices=uniforms.GRADES, default="good")
    add.add_argument("--reorder", type=int, default=1)
    add.add_argument("--description")
    add.add_argument("--on")
    add.set_defaults(handler=_add)

    receive = sub.add_parser("receive", help="take garments into stock")
    receive.add_argument("garment")
    receive.add_argument("--quantity", type=int, required=True)
    receive.add_argument("--on")
    receive.set_defaults(handler=_receive)

    retire = sub.add_parser("retire", help="retire a garment from the catalogue")
    retire.add_argument("garment")
    retire.add_argument("--on")
    retire.set_defaults(handler=_retire)

    write_off = sub.add_parser("write-off", help="write off shelf stock")
    write_off.add_argument("garment")
    write_off.add_argument("--quantity", type=int, default=1)
    write_off.add_argument("--reason", required=True)
    write_off.add_argument("--on")
    write_off.set_defaults(handler=_write_off)

    listing = sub.add_parser("list", help="list catalogue garments")
    listing.add_argument("--kind", choices=uniforms.KINDS)
    listing.add_argument("--status", choices=uniforms.GARMENT_STATUSES)
    listing.add_argument("--low", action="store_true", help="low stock only")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one garment with its issues")
    show.add_argument("garment")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    issue = sub.add_parser("issue", help="issue a garment to a person")
    issue.add_argument("garment")
    issue.add_argument("person")
    issue.add_argument("--due-back", help="YYYY-MM-DD; default a year out")
    issue.add_argument("--note")
    issue.add_argument("--on")
    issue.set_defaults(handler=_issue)

    pay = sub.add_parser("pay", help="pay deposit, or a charge once closed")
    pay.add_argument("issue")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--method", choices=uniforms.PAYMENT_METHODS, default="card")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    ret = sub.add_parser("return", help="take a garment back and settle up")
    ret.add_argument("issue")
    ret.add_argument("--condition", choices=uniforms.RETURN_CONDITIONS, default="good")
    ret.add_argument("--charge", help="dollars; default by condition")
    ret.add_argument("--beyond-repair", action="store_true")
    ret.add_argument("--on")
    ret.set_defaults(handler=_return)

    exchange = sub.add_parser("exchange", help="swap a garment for another size")
    exchange.add_argument("issue")
    exchange.add_argument("garment", help="the new size")
    exchange.add_argument(
        "--condition", choices=uniforms.RETURN_CONDITIONS, default="good"
    )
    exchange.add_argument("--charge", help="dollars; default by condition")
    exchange.add_argument("--on")
    exchange.set_defaults(handler=_exchange)

    issues = sub.add_parser("issues", help="list uniform issues")
    issues.add_argument("--person")
    issues.add_argument("--garment")
    issues.add_argument("--status", choices=uniforms.ISSUE_STATUSES)
    issues.add_argument("--overdue", action="store_true")
    issues.add_argument("--on")
    issues.set_defaults(handler=_issues)

    show_issue = sub.add_parser("show-issue", help="show one issue and payments")
    show_issue.add_argument("issue")
    show_issue.add_argument("--on")
    show_issue.set_defaults(handler=_show_issue)

    send = sub.add_parser("laundry-send", help="send a shelf garment to laundry")
    send.add_argument("garment")
    send.add_argument("--on")
    send.set_defaults(handler=_laundry_send)

    laundry = sub.add_parser("laundry", help="list laundry bundles")
    laundry.add_argument("--status", choices=uniforms.LAUNDRY_STATUSES)
    laundry.add_argument("--on")
    laundry.set_defaults(handler=_laundry)

    collect = sub.add_parser("collect", help="collect a laundry bundle")
    collect.add_argument("laundry")
    collect.add_argument("--on")
    collect.set_defaults(handler=_collect)

    due = sub.add_parser("due", help="overdue, deposits, charges and laundry due")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="uniform stock and money totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
