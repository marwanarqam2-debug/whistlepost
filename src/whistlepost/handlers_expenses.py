"""CLI handlers for volunteer expense claims."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import expenses
from .errors import ValidationError
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _miles_x10(text: str | None) -> int | None:
    if text is None:
        return None
    try:
        miles = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid mileage: {text!r}") from exc
    tenths = miles * 10
    if not miles.is_finite() or tenths != tenths.to_integral_value():
        raise ValidationError(f"mileage is to a tenth of a mile: {text!r}")
    return int(tenths)


def _submit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": expenses.submit_claim(
            store,
            args.actor,
            person_ref=args.person,
            category=args.category,
            description=args.description,
            incurred_on=parse_date(args.incurred),
            submitted_on=_on(args),
            amount_cents=(
                parse_money_cents(args.amount) if args.amount is not None else None
            ),
            miles_x10=_miles_x10(args.miles),
            rate_cents_per_mile=args.rate,
            receipt_ref=args.receipt or "",
            shift_ref=args.shift,
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claims": expenses.list_claims(
            store, status=args.status, person_ref=args.person
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"claim": expenses.show_claim(store, args.ref)}


def _approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": expenses.approve_claim(
            store,
            args.actor,
            args.ref,
            approved_cents=(
                parse_money_cents(args.amount) if args.amount is not None else None
            ),
            reason=args.reason or "",
            on=_on(args),
        )
    }


def _reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": expenses.reject_claim(
            store, args.actor, args.ref, reason=args.reason, on=_on(args)
        )
    }


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "claim": expenses.pay_claim(
            store, args.actor, args.ref, method=args.method, on=_on(args)
        )
    }


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"claim": expenses.withdraw_claim(store, args.actor, args.ref)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return expenses.expense_due(store, on=parse_date(args.on))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return expenses.expense_report(
        store, from_date=parse_date(args.from_date), to_date=parse_date(args.to_date)
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("expense", help="volunteer expense claims")
    sub = cmd.add_subparsers(dest="expense_command", required=True)

    submit = sub.add_parser("submit", help="submit a claim")
    submit.add_argument("--person", required=True)
    submit.add_argument("--category", choices=expenses.CATEGORIES, required=True)
    submit.add_argument("--description", required=True)
    submit.add_argument("--incurred", required=True, help="YYYY-MM-DD")
    submit.add_argument("--amount", help="amount spent, e.g. 12.50 (not mileage)")
    submit.add_argument("--miles", help="miles driven, e.g. 24.5 (mileage only)")
    submit.add_argument(
        "--rate",
        type=int,
        default=expenses.DEFAULT_RATE_CENTS_PER_MILE,
        help="cents per mile snapshot",
    )
    submit.add_argument("--receipt", help="receipt reference")
    submit.add_argument("--shift", help="duty shift the cost was incurred for")
    submit.add_argument("--on", help="submitted date (default today)")
    submit.set_defaults(handler=_submit)

    listing = sub.add_parser("list", help="list claims")
    listing.add_argument("--status", choices=expenses.STATUSES)
    listing.add_argument("--person")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one claim")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    approve = sub.add_parser("approve", help="approve (never your own claim)")
    approve.add_argument("ref")
    approve.add_argument("--amount", help="cut the claim to this amount")
    approve.add_argument("--reason", help="required when cutting")
    approve.add_argument("--on")
    approve.set_defaults(handler=_approve)

    reject = sub.add_parser("reject", help="reject with a reason")
    reject.add_argument("ref")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    reject.set_defaults(handler=_reject)

    pay = sub.add_parser("pay", help="pay an approved claim")
    pay.add_argument("ref")
    pay.add_argument("--method", choices=expenses.PAY_METHODS, default="bank")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    withdraw = sub.add_parser("withdraw", help="withdraw a live claim")
    withdraw.add_argument("ref")
    withdraw.set_defaults(handler=_withdraw)

    due = sub.add_parser("due", help="decisions and payments owed")
    due.add_argument("--on", required=True)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="claimed, approved and paid totals")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
