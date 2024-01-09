"""CLI handlers for insurance policies and claims."""

from __future__ import annotations

import argparse
from typing import Any

from . import insurance
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _quote(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.quote_policy(
        store,
        args.actor,
        insurer_ref=args.insurer,
        kind=args.kind,
        asset_ref=args.asset,
        starts_on=parse_date(args.from_date),
        ends_on=parse_date(args.to_date),
        sum_insured_cents=parse_money_cents(args.sum_insured),
        premium_cents=parse_money_cents(args.premium),
        excess_cents=parse_money_cents(args.excess) if args.excess else 0,
        notes=args.notes or "",
    )


def _activate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.activate_policy(
        store,
        args.actor,
        args.policy,
        paid_cents=parse_money_cents(args.paid),
        method=args.method,
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.cancel_policy(
        store, args.actor, args.policy, reason=args.reason, on=optional_on(args)
    )


def _renew(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.renew_policy(
        store,
        args.actor,
        args.policy,
        premium_cents=parse_money_cents(args.premium) if args.premium else None,
        sum_insured_cents=(
            parse_money_cents(args.sum_insured) if args.sum_insured else None
        ),
        excess_cents=parse_money_cents(args.excess) if args.excess else None,
        term_days=args.term_days,
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = insurance.list_policies(
        store, status=args.status, kind=args.kind, on=optional_on(args)
    )
    return {"policies": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.show_policy(store, args.policy, on=optional_on(args))


def _claim(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.report_claim(
        store,
        args.actor,
        policy_ref=args.policy,
        occurred_on=parse_date(args.occurred),
        reported_on=parse_date(args.reported) if args.reported else None,
        description=args.description,
        claimed_cents=parse_money_cents(args.amount),
        incident_ref=args.incident,
    )


def _approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.approve_claim(
        store,
        args.actor,
        args.claim,
        approved_cents=parse_money_cents(args.amount),
        on=optional_on(args),
    )


def _reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.reject_claim(
        store, args.actor, args.claim, reason=args.reason, on=optional_on(args)
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.pay_claim(
        store, args.actor, args.claim, method=args.method, on=optional_on(args)
    )


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.withdraw_claim(store, args.actor, args.claim)


def _claims(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = insurance.list_claims(store, status=args.status, policy_ref=args.policy)
    return {"claims": rows, "count": len(rows)}


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.cover_check(
        store, kind=args.kind, asset_ref=args.asset, on=parse_date(args.on)
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.insurance_due(
        store, on=optional_on(args), within_days=args.within_days
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return insurance.insurance_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("insurance", help="insurance policies and claims")
    sub = cmd.add_subparsers(dest="insurance_command", required=True)

    quote = sub.add_parser("quote", help="quote a policy over an asset or liability")
    quote.add_argument("--insurer", required=True)
    quote.add_argument("--kind", choices=insurance.POLICY_KINDS, required=True)
    quote.add_argument("--asset", help="locomotive/vehicle number or station code")
    quote.add_argument("--from", dest="from_date", required=True)
    quote.add_argument("--to", dest="to_date", required=True)
    quote.add_argument("--sum-insured", required=True)
    quote.add_argument("--premium", required=True)
    quote.add_argument("--excess")
    quote.add_argument("--notes")
    quote.set_defaults(handler=_quote)

    activate = sub.add_parser("activate", help="pay the premium exactly; cover starts")
    activate.add_argument("policy")
    activate.add_argument("--paid", required=True)
    activate.add_argument("--method", choices=insurance.PAYMENT_METHODS, default="bank")
    activate.add_argument("--on")
    activate.set_defaults(handler=_activate)

    cancel = sub.add_parser("cancel", help="cancel cover; unused premium refunded")
    cancel.add_argument("policy")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    renew = sub.add_parser("renew", help="quote the successor term")
    renew.add_argument("policy")
    renew.add_argument("--premium")
    renew.add_argument("--sum-insured")
    renew.add_argument("--excess")
    renew.add_argument("--term-days", type=int, default=365)
    renew.set_defaults(handler=_renew)

    listing = sub.add_parser("list", help="the policy book")
    listing.add_argument("--status", choices=insurance.POLICY_STATUSES + ("expired",))
    listing.add_argument("--kind", choices=insurance.POLICY_KINDS)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one policy with its claims")
    show.add_argument("policy")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    claim = sub.add_parser("claim", help="report a loss against live cover")
    claim.add_argument("policy")
    claim.add_argument("--occurred", required=True)
    claim.add_argument("--reported")
    claim.add_argument("--description", required=True)
    claim.add_argument("--amount", required=True)
    claim.add_argument("--incident")
    claim.set_defaults(handler=_claim)

    approve = sub.add_parser("approve", help="approve a claim; excess comes off")
    approve.add_argument("claim")
    approve.add_argument("--amount", required=True)
    approve.add_argument("--on")
    approve.set_defaults(handler=_approve)

    reject = sub.add_parser("reject", help="reject a claim with a reason")
    reject.add_argument("claim")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    reject.set_defaults(handler=_reject)

    pay = sub.add_parser("pay", help="the insurer pays an approved claim")
    pay.add_argument("claim")
    pay.add_argument("--method", choices=insurance.PAYMENT_METHODS, default="bank")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    withdraw = sub.add_parser("withdraw", help="withdraw a claim")
    withdraw.add_argument("claim")
    withdraw.set_defaults(handler=_withdraw)

    claims = sub.add_parser("claims", help="the claims book")
    claims.add_argument("--status", choices=insurance.CLAIM_STATUSES)
    claims.add_argument("--policy")
    claims.set_defaults(handler=_claims)

    check = sub.add_parser("check", help="is this risk covered on this date?")
    check.add_argument("--kind", choices=insurance.POLICY_KINDS, required=True)
    check.add_argument("--asset")
    check.add_argument("--on", required=True)
    check.set_defaults(handler=_check)

    due = sub.add_parser("due", help="expiring cover, stale and unpaid claims")
    due.add_argument("--on")
    due.add_argument("--within-days", type=int, default=60)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="premiums, claims and loss ratio")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
