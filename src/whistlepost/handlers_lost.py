"""CLI handlers for lost property."""

from __future__ import annotations

import argparse
from typing import Any

from . import lost
from .store import Store
from .values import parse_date, parse_money_cents


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "item": lost.log_item(
            store,
            args.actor,
            category=args.category,
            description=args.description,
            found_by=args.found_by,
            storage_station_ref=args.stored_at,
            found_on=parse_date(args.on) if args.on else None,
            found_where=args.where,
            service_ref=args.service,
            service_on=parse_date(args.service_on) if args.service_on else None,
            vehicle_ref=args.vehicle,
            finder_contact=args.finder_contact or "",
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "items": lost.list_items(
            store,
            status=args.status,
            category=args.category,
            storage_station_ref=args.stored_at,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "item": lost.show_item(
            store, args.ref, on=parse_date(args.on) if args.on else None
        )
    }


def _transfer(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "item": lost.transfer_item(
            store,
            args.actor,
            args.ref,
            args.station,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _enquire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "enquiry": lost.log_enquiry(
            store,
            args.actor,
            enquirer_name=args.name,
            category=args.category,
            description=args.description,
            lost_on=parse_date(args.lost_on),
            contact=args.contact or "",
            customer_ref=args.customer,
            station_ref=args.station,
            service_ref=args.service,
            service_on=parse_date(args.service_on) if args.service_on else None,
        )
    }


def _enquiries(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"enquiries": lost.list_enquiries(store, status=args.status)}


def _enquiry_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "enquiry": lost.close_enquiry(
            store, args.actor, args.ref, reason=args.reason or ""
        )
    }


def _matches(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lost.matches(store, args.ref, minimum_score=args.minimum)


def _claim(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "item": lost.claim_item(
            store,
            args.actor,
            args.ref,
            claimant_name=args.claimant,
            id_type=args.id_type,
            claimed_on=parse_date(args.on) if args.on else None,
            customer_ref=args.customer,
            enquiry_ref=args.enquiry,
        )
    }


def _dispose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "item": lost.dispose_item(
            store,
            args.actor,
            args.ref,
            method=args.method,
            on=parse_date(args.on) if args.on else None,
            proceeds_cents=parse_money_cents(args.proceeds or "0"),
            notes=args.notes or "",
        )
    }


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lost.disposal_due(store, on=parse_date(args.on) if args.on else None)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lost.lost_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("lost", help="lost property")
    sub = cmd.add_subparsers(dest="lost_command", required=True)

    add = sub.add_parser("add", help="log a found item")
    add.add_argument("--category", choices=lost.CATEGORIES, required=True)
    add.add_argument("--description", required=True)
    add.add_argument("--found-by", required=True)
    add.add_argument("--stored-at", required=True, help="storage station")
    add.add_argument("--on", help="found date, default today")
    add.add_argument("--where", choices=lost.FOUND_WHERE, default="station")
    add.add_argument("--service", help="service it was found on")
    add.add_argument("--service-on", help="service date")
    add.add_argument("--vehicle", help="carriage it was found in")
    add.add_argument("--finder-contact")
    add.set_defaults(handler=_add)

    listing = sub.add_parser("list", help="list found items")
    listing.add_argument("--status")
    listing.add_argument("--category")
    listing.add_argument("--stored-at")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one item")
    show.add_argument("ref")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    transfer = sub.add_parser("transfer", help="move an item to another station")
    transfer.add_argument("ref")
    transfer.add_argument("station")
    transfer.add_argument("--on")
    transfer.set_defaults(handler=_transfer)

    enquire = sub.add_parser("enquire", help="log a lost-property enquiry")
    enquire.add_argument("--name", required=True)
    enquire.add_argument("--category", choices=lost.CATEGORIES, required=True)
    enquire.add_argument("--description", required=True)
    enquire.add_argument("--lost-on", required=True)
    enquire.add_argument("--contact")
    enquire.add_argument("--customer")
    enquire.add_argument("--station")
    enquire.add_argument("--service")
    enquire.add_argument("--service-on")
    enquire.set_defaults(handler=_enquire)

    enquiries = sub.add_parser("enquiries", help="list enquiries")
    enquiries.add_argument("--status")
    enquiries.set_defaults(handler=_enquiries)

    enquiry_close = sub.add_parser("enquiry-close", help="close an enquiry")
    enquiry_close.add_argument("ref")
    enquiry_close.add_argument("--reason")
    enquiry_close.set_defaults(handler=_enquiry_close)

    matches = sub.add_parser("matches", help="ranked items for an enquiry")
    matches.add_argument("ref")
    matches.add_argument("--minimum", type=int, default=40)
    matches.set_defaults(handler=_matches)

    claim = sub.add_parser("claim", help="hand an item back after an ID check")
    claim.add_argument("ref")
    claim.add_argument("--claimant", required=True)
    claim.add_argument("--id-type", choices=lost.ID_TYPES, required=True)
    claim.add_argument("--on")
    claim.add_argument("--customer")
    claim.add_argument("--enquiry")
    claim.set_defaults(handler=_claim)

    dispose = sub.add_parser("dispose", help="dispose of an item past retention")
    dispose.add_argument("ref")
    dispose.add_argument("--method", choices=lost.DISPOSAL_METHODS, required=True)
    dispose.add_argument("--on")
    dispose.add_argument("--proceeds", help="auction proceeds, e.g. 25.00")
    dispose.add_argument("--notes")
    dispose.set_defaults(handler=_dispose)

    due = sub.add_parser("due", help="items past retention awaiting disposal")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="found, claimed and disposal totals")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
