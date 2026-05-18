"""CLI handlers for operational observability."""

from __future__ import annotations

import argparse
from datetime import date
from typing import Any

from . import observability
from .store import Store
from .values import parse_date


def _as_of(args: argparse.Namespace) -> date:
    # The default lives here, stated at the CLI layer; the module
    # itself only ever works to a date it was given.
    return parse_date(args.as_of) if args.as_of else date.today()


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return observability.observability_report(
        store, as_of=_as_of(args), stale_days=args.stale_days
    )


def _actor(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return observability.actor_activity(store, args.actor, as_of=_as_of(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "observability", help="audit-trail activity, staleness and coverage"
    )
    sub = cmd.add_subparsers(dest="observability_command", required=True)

    report = sub.add_parser(
        "report", help="per-book and per-actor activity, stale books, coverage"
    )
    report.add_argument("--as-of", dest="as_of")
    report.add_argument("--stale-days", type=int, default=30)
    report.set_defaults(handler=_report)

    actor = sub.add_parser("actor", help="one actor's audit trail in detail")
    actor.add_argument("actor")
    actor.add_argument("--as-of", dest="as_of")
    actor.set_defaults(handler=_actor)
