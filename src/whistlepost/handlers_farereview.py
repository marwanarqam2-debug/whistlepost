"""CLI handlers for fare reviews."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import farereview
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _proposals(items: list[str]) -> dict[str, int]:
    proposals: dict[str, int] = {}
    for item in items:
        code, sep, amount = item.partition("=")
        if not sep or not code.strip():
            raise ValidationError(f"proposal must look like CODE=12.50: {item!r}")
        proposals[code.strip().upper()] = parse_money_cents(amount)
    return proposals


def _elasticity(text: str) -> int:
    try:
        value = Decimal(text.strip())
    except InvalidOperation as exc:
        raise ValidationError(f"invalid elasticity: {text!r}") from exc
    scaled = value * 100
    if scaled != scaled.to_integral_value():
        raise ValidationError(f"elasticity needs at most two decimals: {text!r}")
    return int(scaled)


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return farereview.create_review(
        store,
        args.actor,
        title=args.title,
        baseline_from=parse_date(args.from_date),
        baseline_to=parse_date(args.to_date),
        proposals=_proposals(args.propose),
        elasticity_x100=_elasticity(args.elasticity),
        notes=args.notes or "",
    )


def _status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return farereview.set_review_status(
            store, args.actor, args.review, status, on=optional_on(args)
        )

    return handler


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = farereview.list_reviews(store, status=args.status)
    return {"reviews": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return farereview.show_review(store, args.review)


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("farereview", help="evidence-based fare reviews")
    sub = cmd.add_subparsers(dest="farereview_command", required=True)

    create = sub.add_parser("create", help="draft a review from a baseline")
    create.add_argument("title")
    create.add_argument("--from", dest="from_date", required=True)
    create.add_argument("--to", dest="to_date", required=True)
    create.add_argument(
        "--propose",
        action="append",
        required=True,
        metavar="CODE=AMOUNT",
        help="proposed fare, repeatable",
    )
    create.add_argument("--elasticity", default="-0.40")
    create.add_argument("--notes")
    create.set_defaults(handler=_create)

    for name, help_text in (
        ("approve", "approve a draft review"),
        ("reject", "reject a draft or approved review"),
        ("apply", "apply an approved review to the fare book"),
    ):
        action = sub.add_parser(name, help=help_text)
        action.add_argument("review")
        action.add_argument("--on")
        status = {"approve": "approved", "reject": "rejected", "apply": "applied"}[name]
        action.set_defaults(handler=_status(status))

    listing = sub.add_parser("list", help="reviews on the book")
    listing.add_argument("--status", choices=tuple(farereview.STATUSES))
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one review, lines and sensitivity")
    show.add_argument("review")
    show.set_defaults(handler=_show)
