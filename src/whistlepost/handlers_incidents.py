"""CLI handlers for incidents and near misses."""

from __future__ import annotations

import argparse
from typing import Any

from . import incidents
from .store import Store
from .values import parse_date, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "incident": incidents.report_incident(
            store,
            args.actor,
            kind=args.kind,
            severity=args.severity,
            occurred_on=parse_date(args.date),
            title=args.title,
            occurred_min=(parse_time_minutes(args.time) if args.time else None),
            station=args.station,
            section=args.section,
            service=args.service,
            service_date=parse_date(args.service_date) if args.service_date else None,
            locomotive=args.locomotive,
            vehicle=args.vehicle,
            reported_by=args.reported_by,
            description=args.description or "",
            immediate_action=args.immediate_action or "",
            on=_on(args),
        )
    }


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "incidents": incidents.list_incidents(
            store,
            status=args.status,
            kind=args.kind,
            severity=args.severity,
            awaiting_notification=args.awaiting_notification,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"incident": incidents.show_incident(store, args.ref)}


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "incident": incidents.set_incident_status(
            store, args.actor, args.ref, args.status
        )
    }


def _notify(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "incident": incidents.notify_regulator(
            store, args.actor, args.ref, on=_on(args)
        )
    }


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "incident": incidents.close_incident(
            store,
            args.actor,
            args.ref,
            root_cause=args.root_cause or "",
            on=_on(args),
        )
    }


def _person(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "incident": incidents.add_incident_person(
            store,
            args.actor,
            args.ref,
            person=args.person,
            role=args.role,
            note=args.note or "",
        )
    }


def _action_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "action": incidents.add_action(
            store,
            args.actor,
            args.ref,
            title=args.title,
            due_on=parse_date(args.due),
            owner=args.owner,
        )
    }


def _actions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "actions": incidents.list_actions(
            store, overdue_only=args.overdue, on=_on(args)
        )
    }


def _action_done(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "action": incidents.complete_action(
            store,
            args.actor,
            args.action_id,
            completion=args.completion or "",
            on=_on(args),
        )
    }


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return incidents.raise_defect(
        store, args.actor, args.ref, title=args.title, on=_on(args)
    )


def _summary(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "incidents": incidents.incident_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
            on=_on(args),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("incident", help="incidents and near misses")
    sub = cmd.add_subparsers(dest="incident_command", required=True)

    report = sub.add_parser("report", help="report an incident or near miss")
    report.add_argument("--kind", choices=incidents.INCIDENT_KINDS, required=True)
    report.add_argument("--severity", choices=incidents.SEVERITIES, required=True)
    report.add_argument("--date", required=True, help="occurred YYYY-MM-DD")
    report.add_argument("--time", help="occurred HH:MM")
    report.add_argument("--title", required=True)
    report.add_argument("--station")
    report.add_argument("--section")
    report.add_argument("--service", help="service code")
    report.add_argument("--service-date")
    report.add_argument("--locomotive")
    report.add_argument("--vehicle")
    report.add_argument("--reported-by", help="person code")
    report.add_argument("--description")
    report.add_argument("--immediate-action")
    report.add_argument("--on", help="today, for backdated entry checks")
    report.set_defaults(handler=_report)

    listing = sub.add_parser("list", help="list incidents")
    listing.add_argument("--status", choices=incidents.INCIDENT_STATUSES)
    listing.add_argument("--kind", choices=incidents.INCIDENT_KINDS)
    listing.add_argument("--severity", choices=incidents.SEVERITIES)
    listing.add_argument("--awaiting-notification", action="store_true")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one incident in full")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    status = sub.add_parser("status", help="investigating / actions_pending")
    status.add_argument("ref")
    status.add_argument("status", choices=("investigating", "actions_pending"))
    status.set_defaults(handler=_status)

    notify = sub.add_parser("notify", help="record regulator notification")
    notify.add_argument("ref")
    notify.add_argument("--on")
    notify.set_defaults(handler=_notify)

    close = sub.add_parser("close", help="close (notification/actions guards)")
    close.add_argument("ref")
    close.add_argument("--root-cause")
    close.add_argument("--on")
    close.set_defaults(handler=_close)

    person = sub.add_parser("person", help="record a person involved")
    person.add_argument("ref")
    person.add_argument("person")
    person.add_argument("--role", choices=incidents.PERSON_ROLES, required=True)
    person.add_argument("--note")
    person.set_defaults(handler=_person)

    action = sub.add_parser("action", help="add an investigation action")
    action.add_argument("ref")
    action.add_argument("title")
    action.add_argument("--due", required=True)
    action.add_argument("--owner", help="person code")
    action.set_defaults(handler=_action_add)

    actions = sub.add_parser("actions", help="list open actions")
    actions.add_argument("--overdue", action="store_true")
    actions.add_argument("--on")
    actions.set_defaults(handler=_actions)

    done = sub.add_parser("action-done", help="complete an action")
    done.add_argument("action_id", type=int)
    done.add_argument("--completion")
    done.add_argument("--on")
    done.set_defaults(handler=_action_done)

    defect = sub.add_parser("defect", help="raise a defect on implicated stock")
    defect.add_argument("ref")
    defect.add_argument("--title")
    defect.add_argument("--on")
    defect.set_defaults(handler=_defect)

    summary = sub.add_parser("summary", help="counts, actions, closure times")
    summary.add_argument("--from", dest="from_date", required=True)
    summary.add_argument("--to", dest="to_date", required=True)
    summary.add_argument("--on")
    summary.set_defaults(handler=_summary)
