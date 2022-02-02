"""CLI handlers for people, competencies and rostering."""

from __future__ import annotations

import argparse
from typing import Any

from . import crew
from .store import Store
from .values import parse_date


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _person_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "person": crew.add_person(
            store,
            args.actor,
            code=args.code,
            name=args.name,
            kind=args.kind,
            home_station=args.home,
            joined_on=parse_date(args.joined) if args.joined else None,
            max_weekly_hours=args.max_weekly_hours,
        )
    }


def _person_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "people": crew.list_people(
            store, status=args.status, kind=args.kind, on=_on(args)
        )
    }


def _person_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"person": crew.show_person(store, args.ref, on=_on(args))}


def _person_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"person": crew.set_person_status(store, args.actor, args.ref, args.status)}


def _competency_grant(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "person": crew.grant_competency(
            store,
            args.actor,
            args.person,
            role=args.role,
            assessed_on=parse_date(args.assessed),
            expires_on=parse_date(args.expires),
        )
    }


def _knowledge_grant(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "person": crew.grant_route_knowledge(
            store,
            args.actor,
            args.person,
            section_ref=args.section,
            expires_on=parse_date(args.expires),
        )
    }


def _unavailable(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "unavailability": crew.add_unavailability(
            store,
            args.actor,
            args.person,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
            reason=args.reason or "",
        )
    }


def _roster_assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "assignment": crew.assign_crew(
            store,
            args.actor,
            service_ref=args.service,
            person_ref=args.person,
            role=args.role,
            on=_on(args),
        )
    }


def _roster_withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "assignment": crew.withdraw_crew(
            store,
            args.actor,
            service_ref=args.service,
            person_ref=args.person,
            on=_on(args),
        )
    }


def _roster_service(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"roster": crew.roster_for_service(store, args.service, on=_on(args))}


def _roster_person(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "turns": crew.roster_for_person(
            store,
            args.person,
            from_date=parse_date(args.from_date) if args.from_date else None,
            to_date=parse_date(args.to_date) if args.to_date else None,
        )
    }


def _expiring(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "expiring": crew.expiring_competencies(
            store, within_days=args.within_days, on=_on(args)
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    person = subparsers.add_parser("person", help="staff and volunteers")
    person_sub = person.add_subparsers(dest="person_command", required=True)

    add = person_sub.add_parser("add", help="add a person")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", choices=crew.PERSON_KINDS, default="volunteer")
    add.add_argument("--home", help="home station code")
    add.add_argument("--joined", help="YYYY-MM-DD")
    add.add_argument("--max-weekly-hours", type=int)
    add.set_defaults(handler=_person_add)

    listing = person_sub.add_parser("list", help="list people")
    listing.add_argument("--status", choices=sorted(crew.PERSON_STATUSES))
    listing.add_argument("--kind", choices=crew.PERSON_KINDS)
    listing.add_argument("--on")
    listing.set_defaults(handler=_person_list)

    show = person_sub.add_parser("show", help="show one person")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_person_show)

    status = person_sub.add_parser("status", help="active/suspended/left")
    status.add_argument("ref")
    status.add_argument("status", choices=sorted(crew.PERSON_STATUSES))
    status.set_defaults(handler=_person_status)

    competency = person_sub.add_parser("competency", help="grant a role competency")
    competency.add_argument("person")
    competency.add_argument("role", choices=crew.ROLES)
    competency.add_argument("--assessed", required=True, help="YYYY-MM-DD")
    competency.add_argument("--expires", required=True, help="YYYY-MM-DD")
    competency.set_defaults(handler=_competency_grant)

    knowledge = person_sub.add_parser(
        "route-knowledge", help="grant knowledge of a section"
    )
    knowledge.add_argument("person")
    knowledge.add_argument("section")
    knowledge.add_argument("--expires", required=True, help="YYYY-MM-DD")
    knowledge.set_defaults(handler=_knowledge_grant)

    unavailable = person_sub.add_parser("unavailable", help="mark a person unavailable")
    unavailable.add_argument("person")
    unavailable.add_argument("--from", dest="from_date", required=True)
    unavailable.add_argument("--to", dest="to_date", required=True)
    unavailable.add_argument("--reason")
    unavailable.set_defaults(handler=_unavailable)

    expiring = person_sub.add_parser(
        "expiring", help="competencies/knowledge lapsing soon"
    )
    expiring.add_argument("--within-days", type=int, default=90)
    expiring.add_argument("--on")
    expiring.set_defaults(handler=_expiring)

    roster = subparsers.add_parser("roster", help="crew rostering")
    roster_sub = roster.add_subparsers(dest="roster_command", required=True)

    assign = roster_sub.add_parser("assign", help="roster a person on a train")
    assign.add_argument("service")
    assign.add_argument("person")
    assign.add_argument("role", choices=crew.ROLES)
    assign.add_argument("--on", help="service date YYYY-MM-DD")
    assign.set_defaults(handler=_roster_assign)

    withdraw = roster_sub.add_parser("withdraw", help="take a person off a train")
    withdraw.add_argument("service")
    withdraw.add_argument("person")
    withdraw.add_argument("--on")
    withdraw.set_defaults(handler=_roster_withdraw)

    service = roster_sub.add_parser("service", help="crew and gaps for a train")
    service.add_argument("service")
    service.add_argument("--on")
    service.set_defaults(handler=_roster_service)

    turns = roster_sub.add_parser("person", help="turns rostered for a person")
    turns.add_argument("person")
    turns.add_argument("--from", dest="from_date")
    turns.add_argument("--to", dest="to_date")
    turns.set_defaults(handler=_roster_person)
