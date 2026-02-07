"""CLI handlers for competency succession."""

from __future__ import annotations

import argparse
from typing import Any

from . import succession
from .crew import ROLES
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _depth(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return succession.depth_report(
        store,
        on=optional_on(args),
        min_depth=args.min_depth,
        expiry_days=args.expiry_days,
    )


def _plan_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return succession.create_plan(
        store,
        args.actor,
        role=args.role,
        candidate_ref=args.candidate,
        mentor_ref=args.mentor,
        target_on=parse_date(args.target),
        on=optional_on(args),
        notes=args.notes or "",
    )


def _plan_status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return succession.set_plan_status(
            store, args.actor, args.plan, status, on=optional_on(args)
        )

    return handler


def _plan_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = succession.list_plans(store, status=args.status, role=args.role)
    return {"plans": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return succession.succession_report(
        store, on=optional_on(args), min_depth=args.min_depth
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "succession", help="competency depth and succession plans"
    )
    sub = cmd.add_subparsers(dest="succession_command", required=True)

    depth = sub.add_parser("depth", help="holders and depth verdict per role")
    depth.add_argument("--on")
    depth.add_argument("--min-depth", type=int, default=succession.DEFAULT_MIN_DEPTH)
    depth.add_argument(
        "--expiry-days", type=int, default=succession.DEFAULT_EXPIRY_DAYS
    )
    depth.set_defaults(handler=_depth)

    plan = sub.add_parser("plan", help="succession plans")
    plan_sub = plan.add_subparsers(dest="plan_command", required=True)
    add = plan_sub.add_parser("add", help="plan a candidate into a role")
    add.add_argument("--role", choices=ROLES, required=True)
    add.add_argument("--candidate", required=True)
    add.add_argument("--mentor", required=True)
    add.add_argument("--target", required=True)
    add.add_argument("--on")
    add.add_argument("--notes")
    add.set_defaults(handler=_plan_add)
    for name, help_text in (
        ("start", "move a plan into training"),
        ("ready", "mark ready once the competency is held"),
        ("abandon", "abandon a plan"),
    ):
        action = plan_sub.add_parser(name, help=help_text)
        action.add_argument("plan")
        action.add_argument("--on")
        status = {
            "start": "in_training",
            "ready": "ready",
            "abandon": "abandoned",
        }[name]
        action.set_defaults(handler=_plan_status(status))
    listing = plan_sub.add_parser("list", help="plans on the book")
    listing.add_argument("--status", choices=tuple(succession.STATUSES))
    listing.add_argument("--role", choices=ROLES)
    listing.set_defaults(handler=_plan_list)

    report = sub.add_parser(
        "report", help="depth, key people, uncovered roles and plans"
    )
    report.add_argument("--on")
    report.add_argument("--min-depth", type=int, default=succession.DEFAULT_MIN_DEPTH)
    report.set_defaults(handler=_report)
