"""CLI handlers for the risk register."""

from __future__ import annotations

import argparse
from typing import Any

from . import risks
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return risks.create_hazard(
        store,
        args.actor,
        title=args.title,
        category=args.category,
        likelihood=args.likelihood,
        severity=args.severity,
        owner_ref=args.owner,
        review_due_on=parse_date(args.review_due),
        station_ref=args.station,
        section_ref=args.section,
        description=args.description or "",
    )


def _control(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return risks.add_control(
        store,
        args.actor,
        args.hazard,
        kind=args.kind,
        description=args.description,
        on=optional_on(args),
    )


def _review(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return risks.review_hazard(
        store,
        args.actor,
        args.hazard,
        reviewer_ref=args.reviewer,
        residual_likelihood=args.likelihood,
        residual_severity=args.severity,
        decision=args.decision,
        on=optional_on(args),
        next_review_on=parse_date(args.next_review) if args.next_review else None,
        notes=args.notes or "",
    )


def _status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return risks.set_hazard_status(
            store,
            args.actor,
            args.hazard,
            status,
            reason=getattr(args, "reason", "") or "",
            on=optional_on(args),
        )

    return handler


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = risks.list_hazards(
        store, status=args.status, category=args.category, on=optional_on(args)
    )
    return {"hazards": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return risks.show_hazard(store, args.hazard, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return risks.risk_report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("risks", help="hazard risk register")
    sub = cmd.add_subparsers(dest="risks_command", required=True)

    add = sub.add_parser("add", help="record a hazard")
    add.add_argument("title")
    add.add_argument("--category", choices=risks.CATEGORIES, required=True)
    add.add_argument("--likelihood", type=int, required=True)
    add.add_argument("--severity", type=int, required=True)
    add.add_argument("--owner", required=True)
    add.add_argument("--review-due", required=True)
    add.add_argument("--station")
    add.add_argument("--section")
    add.add_argument("--description")
    add.set_defaults(handler=_add)

    control = sub.add_parser("control", help="add a control to a hazard")
    control.add_argument("hazard")
    control.add_argument("--kind", choices=risks.CONTROL_KINDS, required=True)
    control.add_argument("--description", required=True)
    control.add_argument("--on")
    control.set_defaults(handler=_control)

    review = sub.add_parser("review", help="re-score residual risk")
    review.add_argument("hazard")
    review.add_argument("--reviewer", required=True)
    review.add_argument("--likelihood", type=int, required=True)
    review.add_argument("--severity", type=int, required=True)
    review.add_argument("--decision", choices=risks.DECISIONS, required=True)
    review.add_argument("--on")
    review.add_argument("--next-review")
    review.add_argument("--notes")
    review.set_defaults(handler=_review)

    for name, help_text in (
        ("mitigate", "mark a hazard as being mitigated"),
        ("accept", "formally accept a hazard with a reason"),
        ("close", "close a hazard whose residual risk allows it"),
        ("reopen", "return a hazard to open"),
    ):
        action = sub.add_parser(name, help=help_text)
        action.add_argument("hazard")
        action.add_argument("--on")
        if name == "accept":
            action.add_argument("--reason", required=True)
        status = {
            "mitigate": "mitigating",
            "accept": "accepted",
            "close": "closed",
            "reopen": "open",
        }[name]
        action.set_defaults(handler=_status(status))

    listing = sub.add_parser("list", help="hazards by residual risk")
    listing.add_argument("--status", choices=tuple(risks.STATUSES))
    listing.add_argument("--category", choices=risks.CATEGORIES)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one hazard, controls and reviews")
    show.add_argument("hazard")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    report = sub.add_parser(
        "report", help="bands, overdue reviews and incident categories"
    )
    report.add_argument("--on")
    report.set_defaults(handler=_report)
