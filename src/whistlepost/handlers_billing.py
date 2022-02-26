"""CLI handlers for customers and invoices."""

from __future__ import annotations

import argparse
from typing import Any

from . import billing
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _customer_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "customer": billing.add_customer(
            store,
            args.actor,
            name=args.name,
            email=args.email or "",
            phone=args.phone or "",
            kind=args.kind,
            code=args.code,
        )
    }


def _customer_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"customers": billing.list_customers(store, status=args.status)}


def _customer_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"customer": billing.show_customer(store, args.ref)}


def _customer_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "customer": billing.set_customer_status(
            store, args.actor, args.ref, args.status
        )
    }


def _invoice_create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "invoice": billing.create_invoice(store, args.actor, customer=args.customer)
    }


def _invoice_line(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "invoice": billing.add_line(
            store,
            args.actor,
            args.ref,
            description=args.description,
            unit_cents=parse_money_cents(args.unit_price),
            quantity=args.quantity,
        )
    }


def _invoice_issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "invoice": billing.issue_invoice(
            store, args.actor, args.ref, on=_on(args), due_days=args.due_days
        )
    }


def _invoice_pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "invoice": billing.pay_invoice(
            store,
            args.actor,
            args.ref,
            amount_cents=parse_money_cents(args.amount),
            method=args.method,
            reference=args.reference or "",
            on=_on(args),
        )
    }


def _invoice_void(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "invoice": billing.void_invoice(
            store, args.actor, args.ref, reason=args.reason or ""
        )
    }


def _invoice_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "invoices": billing.list_invoices(
            store,
            status=args.status,
            customer=args.customer,
            overdue_only=args.overdue,
            on=_on(args),
        )
    }


def _invoice_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"invoice": billing.show_invoice(store, args.ref, on=_on(args))}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "billing": billing.billing_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
            on=_on(args),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("customer", help="customers who hire and owe")
    sub = cmd.add_subparsers(dest="customer_command", required=True)

    add = sub.add_parser("add", help="add a customer")
    add.add_argument("name")
    add.add_argument("--email")
    add.add_argument("--phone")
    add.add_argument("--kind", choices=billing.CUSTOMER_KINDS, default="individual")
    add.add_argument("--code", help="customer code (default auto C0001...)")
    add.set_defaults(handler=_customer_add)

    listing = sub.add_parser("list", help="list customers")
    listing.add_argument("--status", choices=("active", "blocked"))
    listing.set_defaults(handler=_customer_list)

    show = sub.add_parser("show", help="show one customer")
    show.add_argument("ref")
    show.set_defaults(handler=_customer_show)

    status = sub.add_parser("status", help="block/reactivate a customer")
    status.add_argument("ref")
    status.add_argument("status", choices=("active", "blocked"))
    status.set_defaults(handler=_customer_status)

    inv = subparsers.add_parser("invoice", help="invoices and payments")
    isub = inv.add_subparsers(dest="invoice_command", required=True)

    create = isub.add_parser("create", help="draft an invoice for a customer")
    create.add_argument("customer")
    create.set_defaults(handler=_invoice_create)

    line = isub.add_parser("line", help="add a line to a draft invoice")
    line.add_argument("ref")
    line.add_argument("description")
    line.add_argument("--unit-price", required=True, help="e.g. 120.00")
    line.add_argument("--quantity", type=int, default=1)
    line.set_defaults(handler=_invoice_line)

    issue = isub.add_parser("issue", help="issue a draft invoice")
    issue.add_argument("ref")
    issue.add_argument("--on")
    issue.add_argument("--due-days", type=int, default=billing.DEFAULT_DUE_DAYS)
    issue.set_defaults(handler=_invoice_issue)

    pay = isub.add_parser("pay", help="record a payment")
    pay.add_argument("ref")
    pay.add_argument("amount", help="e.g. 250.00")
    pay.add_argument("--method", choices=billing.PAYMENT_METHODS, default="bank")
    pay.add_argument("--reference")
    pay.add_argument("--on")
    pay.set_defaults(handler=_invoice_pay)

    void = isub.add_parser("void", help="void an unpaid invoice")
    void.add_argument("ref")
    void.add_argument("--reason")
    void.set_defaults(handler=_invoice_void)

    ilist = isub.add_parser("list", help="list invoices")
    ilist.add_argument("--status", choices=billing.INVOICE_STATUSES)
    ilist.add_argument("--customer")
    ilist.add_argument("--overdue", action="store_true")
    ilist.add_argument("--on")
    ilist.set_defaults(handler=_invoice_list)

    ishow = isub.add_parser("show", help="show one invoice with lines/payments")
    ishow.add_argument("ref")
    ishow.add_argument("--on")
    ishow.set_defaults(handler=_invoice_show)

    report = isub.add_parser("report", help="invoiced, collected, outstanding")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.add_argument("--on")
    report.set_defaults(handler=_report)
