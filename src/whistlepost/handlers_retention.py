"""CLI handlers for volunteer retention."""

from __future__ import annotations

import argparse
from typing import Any

from . import retention
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _person(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return retention.person_retention(
        store, args.person, on=optional_on(args), quiet_days=args.quiet_days
    )


def _at_risk(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return retention.at_risk(store, on=optional_on(args), quiet_days=args.quiet_days)


def _milestones(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return retention.milestones_due(
        store, on=optional_on(args), within_days=args.within_days
    )


def _award_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return retention.record_award(
        store,
        args.actor,
        person_ref=args.person,
        milestone_years=args.years,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _award_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = retention.list_awards(store, person_ref=args.person)
    return {"awards": rows, "count": len(rows)}


def _checkin_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return retention.record_checkin(
        store,
        args.actor,
        person_ref=args.person,
        kind=args.kind,
        outcome=args.outcome,
        on=optional_on(args),
        mentor_ref=args.mentor,
        follow_up_on=parse_date(args.follow_up) if args.follow_up else None,
        notes=args.notes or "",
    )


def _checkin_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = retention.list_checkins(
        store,
        person_ref=args.person,
        kind=args.kind,
        overdue_on=parse_date(args.overdue_on) if args.overdue_on else None,
    )
    return {"checkins": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return retention.retention_report(
        store, on=optional_on(args), quiet_days=args.quiet_days
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "retention", help="volunteer retention, awards and check-ins"
    )
    sub = cmd.add_subparsers(dest="retention_command", required=True)

    person = sub.add_parser("person", help="one person's turns and standing")
    person.add_argument("person")
    person.add_argument("--on")
    person.add_argument("--quiet-days", type=int, default=retention.DEFAULT_QUIET_DAYS)
    person.set_defaults(handler=_person)

    risk = sub.add_parser("at-risk", help="quiet or never-active volunteers")
    risk.add_argument("--on")
    risk.add_argument("--quiet-days", type=int, default=retention.DEFAULT_QUIET_DAYS)
    risk.set_defaults(handler=_at_risk)

    milestones = sub.add_parser(
        "milestones", help="long-service anniversaries due or near"
    )
    milestones.add_argument("--on")
    milestones.add_argument("--within-days", type=int, default=0)
    milestones.set_defaults(handler=_milestones)

    award = sub.add_parser("award", help="long-service awards")
    award_sub = award.add_subparsers(dest="award_command", required=True)
    add = award_sub.add_parser("add", help="present a milestone award")
    add.add_argument("person")
    add.add_argument("--years", type=int, choices=retention.MILESTONES, required=True)
    add.add_argument("--on")
    add.add_argument("--notes")
    add.set_defaults(handler=_award_add)
    listing = award_sub.add_parser("list", help="awards on the book")
    listing.add_argument("--person")
    listing.set_defaults(handler=_award_list)

    checkin = sub.add_parser("checkin", help="retention conversations")
    checkin_sub = checkin.add_subparsers(dest="checkin_command", required=True)
    add_c = checkin_sub.add_parser("add", help="record a check-in")
    add_c.add_argument("person")
    add_c.add_argument("--kind", choices=retention.CHECKIN_KINDS, required=True)
    add_c.add_argument("--outcome", choices=retention.OUTCOMES, required=True)
    add_c.add_argument("--on")
    add_c.add_argument("--mentor", help="mentor person code (mentor kind)")
    add_c.add_argument("--follow-up")
    add_c.add_argument("--notes")
    add_c.set_defaults(handler=_checkin_add)
    list_c = checkin_sub.add_parser("list", help="check-ins on the book")
    list_c.add_argument("--person")
    list_c.add_argument("--kind", choices=retention.CHECKIN_KINDS)
    list_c.add_argument("--overdue-on", help="only follow-ups overdue on DATE")
    list_c.set_defaults(handler=_checkin_list)

    report = sub.add_parser("report", help="cohorts, standings and action lists")
    report.add_argument("--on")
    report.add_argument("--quiet-days", type=int, default=retention.DEFAULT_QUIET_DAYS)
    report.set_defaults(handler=_report)
