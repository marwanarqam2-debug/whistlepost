"""CLI handlers for drone pilots and flights."""

from __future__ import annotations

import argparse
from typing import Any

from . import drones
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_time_minutes


def _pilot_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.register_pilot(
        store,
        args.actor,
        args.person,
        operator_ref=args.operator_ref,
        commercial=args.commercial,
        insurance_ref=args.insurance_ref or "",
        insurance_expires_on=(
            parse_date(args.insurance_expires) if args.insurance_expires else None
        ),
        on=optional_on(args),
    )


def _pilot_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = drones.list_pilots(store, status=args.status, on=optional_on(args))
    return {"pilots": rows, "count": len(rows)}


def _pilot_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.show_pilot(store, args.pilot, on=optional_on(args))


def _pilot_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.set_pilot_status(
        store,
        args.actor,
        args.pilot,
        args.status,
        reason=args.reason,
        on=optional_on(args),
    )


def _insurance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.renew_insurance(
        store,
        args.actor,
        args.pilot,
        insurance_ref=args.ref,
        expires_on=parse_date(args.expires),
        on=optional_on(args),
    )


def _request(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.request_flight(
        store,
        args.actor,
        pilot_ref=args.pilot,
        purpose=args.purpose,
        flight_date=parse_date(args.date),
        start_min=parse_time_minutes(args.start),
        end_min=parse_time_minutes(args.end),
        max_altitude_m=args.altitude,
        min_distance_m=args.distance,
        station_ref=args.station,
        section_ref=args.section,
        over_neighbouring_land=args.neighbouring_land,
        landowner_consent=args.consent,
        consent_ref=args.consent_ref or "",
        fee_cents=args.fee_cents,
        on=optional_on(args),
    )


def _approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.approve_flight(
        store,
        args.actor,
        args.flight,
        approver_ref=args.by,
        note=args.note or "",
        on=optional_on(args),
    )


def _reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.reject_flight(
        store,
        args.actor,
        args.flight,
        approver_ref=args.by,
        reason=args.reason,
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.cancel_flight(
        store, args.actor, args.flight, reason=args.reason, on=optional_on(args)
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.complete_flight(
        store,
        args.actor,
        args.flight,
        outcome_note=args.note,
        incident_ref=args.incident,
        on=optional_on(args),
    )


def _link_incident(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.link_incident(store, args.actor, args.flight, args.incident)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = drones.list_flights(
        store,
        pilot_ref=args.pilot,
        status=args.status,
        purpose=args.purpose,
        from_date=parse_date(args.from_date) if args.from_date else None,
        to_date=parse_date(args.to_date) if args.to_date else None,
    )
    return {"flights": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.show_flight(store, args.flight)


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.due_list(store, on=optional_on(args), within_days=args.within_days)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drones.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("drones", help="drone pilots and flights")
    sub = cmd.add_subparsers(dest="drones_command", required=True)

    pilot_add = sub.add_parser("pilot-add", help="register a pilot")
    pilot_add.add_argument("person")
    pilot_add.add_argument("--operator-ref", required=True)
    pilot_add.add_argument("--commercial", action="store_true")
    pilot_add.add_argument("--insurance-ref")
    pilot_add.add_argument("--insurance-expires", help="YYYY-MM-DD")
    pilot_add.add_argument("--on", help="registration date")
    pilot_add.set_defaults(handler=_pilot_add)

    pilot_list = sub.add_parser("pilot-list", help="list pilots")
    pilot_list.add_argument("--status", choices=tuple(drones.PILOT_STATUSES))
    pilot_list.add_argument("--on")
    pilot_list.set_defaults(handler=_pilot_list)

    pilot_show = sub.add_parser("pilot-show", help="show one pilot")
    pilot_show.add_argument("pilot")
    pilot_show.add_argument("--on")
    pilot_show.set_defaults(handler=_pilot_show)

    pilot_status = sub.add_parser("pilot-status", help="suspend / retire a pilot")
    pilot_status.add_argument("pilot")
    pilot_status.add_argument("status", choices=tuple(drones.PILOT_STATUSES))
    pilot_status.add_argument("--reason", required=True)
    pilot_status.add_argument("--on")
    pilot_status.set_defaults(handler=_pilot_status)

    insurance = sub.add_parser("insurance", help="renew pilot insurance")
    insurance.add_argument("pilot")
    insurance.add_argument("--ref", required=True)
    insurance.add_argument("--expires", required=True, help="YYYY-MM-DD")
    insurance.add_argument("--on")
    insurance.set_defaults(handler=_insurance)

    request = sub.add_parser("request", help="request a flight")
    request.add_argument("--pilot", required=True)
    request.add_argument("--purpose", choices=drones.PURPOSES, required=True)
    request.add_argument("--station")
    request.add_argument("--section")
    request.add_argument("--date", required=True, help="YYYY-MM-DD")
    request.add_argument("--start", required=True, help="HH:MM")
    request.add_argument("--end", required=True, help="HH:MM")
    request.add_argument("--altitude", type=int, required=True, help="metres")
    request.add_argument("--distance", type=int, required=True, help="metres")
    request.add_argument("--neighbouring-land", action="store_true")
    request.add_argument("--consent", action="store_true")
    request.add_argument("--consent-ref")
    request.add_argument("--fee-cents", type=int, default=0)
    request.add_argument("--on", help="request date")
    request.set_defaults(handler=_request)

    approve = sub.add_parser("approve", help="approve a requested flight")
    approve.add_argument("flight")
    approve.add_argument("--by", required=True, help="approving station master")
    approve.add_argument("--note")
    approve.add_argument("--on")
    approve.set_defaults(handler=_approve)

    reject = sub.add_parser("reject", help="reject a requested flight")
    reject.add_argument("flight")
    reject.add_argument("--by", required=True, help="deciding station master")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    reject.set_defaults(handler=_reject)

    cancel = sub.add_parser("cancel", help="cancel a flight")
    cancel.add_argument("flight")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    complete = sub.add_parser("complete", help="record a flight as flown")
    complete.add_argument("flight")
    complete.add_argument("--note", required=True)
    complete.add_argument("--incident")
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    link = sub.add_parser("link-incident", help="link a flown flight's incident")
    link.add_argument("flight")
    link.add_argument("incident")
    link.set_defaults(handler=_link_incident)

    listing = sub.add_parser("list", help="list flights")
    listing.add_argument("--pilot")
    listing.add_argument("--status", choices=tuple(drones.FLIGHT_STATUSES))
    listing.add_argument("--purpose", choices=drones.PURPOSES)
    listing.add_argument("--from", dest="from_date", help="YYYY-MM-DD")
    listing.add_argument("--to", dest="to_date", help="YYYY-MM-DD")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one flight")
    show.add_argument("flight")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="expiring cover and upcoming flights")
    due.add_argument("--within-days", type=int, default=60)
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="pilot and flight totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
