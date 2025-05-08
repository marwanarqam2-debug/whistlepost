"""CLI handlers for lineside patrols."""

from __future__ import annotations

import argparse
from typing import Any

from . import patrols
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_time_minutes


def _route_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.add_route(
        store,
        args.actor,
        name=args.name,
        section_ref=args.section,
        from_chainage_m=args.from_m,
        to_chainage_m=args.to_m,
        frequency=args.frequency,
        anchor_on=parse_date(args.anchor),
        side=args.side,
        on=optional_on(args),
    )


def _route_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.set_route_status(
        store, args.actor, args.route, args.status, on=optional_on(args)
    )


def _routes(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = patrols.list_routes(
        store,
        status=args.status,
        section_ref=args.section,
        frequency=args.frequency,
        on=optional_on(args),
    )
    return {"routes": rows, "count": len(rows)}


def _route_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.show_route(store, args.route, on=optional_on(args))


def _due_dates(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.due_dates(
        store,
        args.route,
        from_on=parse_date(args.from_date),
        to_on=parse_date(args.to_date),
    )


def _schedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.schedule(
        store,
        args.actor,
        args.route,
        person_ref=args.person,
        patrol_on=parse_date(args.date),
        start_min=parse_time_minutes(args.start),
        end_min=parse_time_minutes(args.end) if args.end else None,
        on=optional_on(args),
    )


def _plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.plan(
        store,
        args.actor,
        args.route,
        person_ref=args.person,
        from_on=parse_date(args.from_date),
        to_on=parse_date(args.to_date),
        start_min=parse_time_minutes(args.start),
        on=optional_on(args),
    )


def _assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.assign(
        store,
        args.actor,
        args.patrol,
        person_ref=args.person,
        on=optional_on(args),
    )


def _reschedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.reschedule(
        store,
        args.actor,
        args.patrol,
        patrol_on=parse_date(args.date),
        start_min=parse_time_minutes(args.start) if args.start else None,
        end_min=parse_time_minutes(args.end) if args.end else None,
        on=optional_on(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.cancel(
        store,
        args.actor,
        args.patrol,
        reason=args.reason,
        weather=args.weather,
        on=optional_on(args),
    )


def _missed(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.mark_missed(store, args.actor, args.patrol, on=optional_on(args))


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.complete(
        store,
        args.actor,
        args.patrol,
        actual_start_min=parse_time_minutes(args.actual_start),
        actual_end_min=parse_time_minutes(args.actual_end),
        covered_from_m=args.covered_from,
        covered_to_m=args.covered_to,
        weather=args.weather,
        notes=args.notes,
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = patrols.list_patrols(
        store,
        status=args.status,
        route_ref=args.route,
        person_ref=args.person,
        from_on=parse_date(args.from_date) if args.from_date else None,
        to_on=parse_date(args.to_date) if args.to_date else None,
        on=optional_on(args),
    )
    return {"patrols": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.show_patrol(store, args.patrol, on=optional_on(args))


def _finding_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.add_finding(
        store,
        args.actor,
        args.patrol,
        kind=args.kind,
        chainage_m=args.chainage,
        severity=args.severity,
        description=args.description,
        station_ref=args.station,
        owner_ref=args.owner,
        on=optional_on(args),
    )


def _findings(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = patrols.list_findings(
        store,
        kind=args.kind,
        severity=args.severity,
        route_ref=args.route,
        on=optional_on(args),
    )
    return {"findings": rows, "count": len(rows)}


def _actions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = patrols.list_actions(
        store,
        status=args.status,
        owner_ref=args.owner,
        overdue_only=args.overdue,
        on=optional_on(args),
    )
    return {"actions": rows, "count": len(rows)}


def _action_assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.assign_action(
        store,
        args.actor,
        args.action,
        owner_ref=args.owner,
        on=optional_on(args),
    )


def _action_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.close_action(
        store,
        args.actor,
        args.action,
        evidence=args.evidence,
        on=optional_on(args),
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return patrols.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("patrol", help="lineside patrols")
    sub = cmd.add_subparsers(dest="patrol_command", required=True)

    route_add = sub.add_parser("route-add", help="define a patrol route")
    route_add.add_argument("--name", required=True)
    route_add.add_argument("--section", required=True)
    route_add.add_argument(
        "--from-m", type=int, required=True, help="from chainage, metres"
    )
    route_add.add_argument(
        "--to-m", type=int, required=True, help="to chainage, metres"
    )
    route_add.add_argument("--side", choices=patrols.SIDES, default="both")
    route_add.add_argument("--frequency", choices=patrols.FREQUENCIES, required=True)
    route_add.add_argument("--anchor", required=True, help="first due date")
    route_add.add_argument("--on")
    route_add.set_defaults(handler=_route_add)

    route_status = sub.add_parser("route-status", help="suspend or retire")
    route_status.add_argument("route")
    route_status.add_argument("status", choices=sorted(patrols.ROUTE_STATUSES))
    route_status.add_argument("--on")
    route_status.set_defaults(handler=_route_status)

    routes = sub.add_parser("routes", help="list patrol routes")
    routes.add_argument("--status", choices=sorted(patrols.ROUTE_STATUSES))
    routes.add_argument("--section")
    routes.add_argument("--frequency", choices=patrols.FREQUENCIES)
    routes.add_argument("--on")
    routes.set_defaults(handler=_routes)

    route_show = sub.add_parser("route-show", help="show one route")
    route_show.add_argument("route")
    route_show.add_argument("--on")
    route_show.set_defaults(handler=_route_show)

    due_dates = sub.add_parser("due-dates", help="generated due dates")
    due_dates.add_argument("route")
    due_dates.add_argument("--from", dest="from_date", required=True)
    due_dates.add_argument("--to", dest="to_date", required=True)
    due_dates.set_defaults(handler=_due_dates)

    schedule = sub.add_parser("schedule", help="schedule one patrol")
    schedule.add_argument("route")
    schedule.add_argument("--person", required=True)
    schedule.add_argument("--date", required=True)
    schedule.add_argument("--start", required=True, help="HH:MM")
    schedule.add_argument("--end", help="HH:MM (default: expected walk)")
    schedule.add_argument("--on")
    schedule.set_defaults(handler=_schedule)

    plan = sub.add_parser("plan", help="schedule every due date in a range")
    plan.add_argument("route")
    plan.add_argument("--person", required=True)
    plan.add_argument("--from", dest="from_date", required=True)
    plan.add_argument("--to", dest="to_date", required=True)
    plan.add_argument("--start", required=True, help="HH:MM")
    plan.add_argument("--on")
    plan.set_defaults(handler=_plan)

    assign = sub.add_parser("assign", help="give a patrol to another walker")
    assign.add_argument("patrol")
    assign.add_argument("--person", required=True)
    assign.add_argument("--on")
    assign.set_defaults(handler=_assign)

    move = sub.add_parser("reschedule", help="move a patrol")
    move.add_argument("patrol")
    move.add_argument("--date", required=True)
    move.add_argument("--start")
    move.add_argument("--end")
    move.add_argument("--on")
    move.set_defaults(handler=_reschedule)

    cancel = sub.add_parser("cancel", help="cancel a patrol")
    cancel.add_argument("patrol")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument(
        "--weather",
        choices=patrols.WEATHERS,
        help="severe weather, for a weather cancellation",
    )
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    missed = sub.add_parser("missed", help="mark a patrol missed")
    missed.add_argument("patrol")
    missed.add_argument("--on")
    missed.set_defaults(handler=_missed)

    complete = sub.add_parser("complete", help="record a walked patrol")
    complete.add_argument("patrol")
    complete.add_argument("--actual-start", required=True, help="HH:MM")
    complete.add_argument("--actual-end", required=True, help="HH:MM")
    complete.add_argument(
        "--covered-from", type=int, help="chainage walked from, metres"
    )
    complete.add_argument("--covered-to", type=int, help="chainage walked to, metres")
    complete.add_argument("--weather", choices=patrols.WEATHERS, default="clear")
    complete.add_argument(
        "--notes", default="", help="required when the walk fell short"
    )
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)

    listing = sub.add_parser("list", help="list patrols")
    listing.add_argument("--status", choices=patrols.PATROL_STATUSES)
    listing.add_argument("--route")
    listing.add_argument("--person")
    listing.add_argument("--from", dest="from_date")
    listing.add_argument("--to", dest="to_date")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one patrol with its findings")
    show.add_argument("patrol")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    finding = sub.add_parser("finding-add", help="record a patrol finding")
    finding.add_argument("patrol")
    finding.add_argument("--kind", choices=patrols.FINDING_KINDS, required=True)
    finding.add_argument("--chainage", type=int, required=True, help="chainage, metres")
    finding.add_argument("--severity", choices=patrols.SEVERITIES)
    finding.add_argument("--description", default="")
    finding.add_argument("--station", help="nearest end station")
    finding.add_argument("--owner", help="action owner")
    finding.add_argument("--on")
    finding.set_defaults(handler=_finding_add)

    findings = sub.add_parser("findings", help="list findings")
    findings.add_argument("--kind", choices=patrols.FINDING_KINDS)
    findings.add_argument("--severity", choices=patrols.SEVERITIES)
    findings.add_argument("--route")
    findings.add_argument("--on")
    findings.set_defaults(handler=_findings)

    actions = sub.add_parser("actions", help="list follow-up actions")
    actions.add_argument("--status", choices=("open", "closed"))
    actions.add_argument("--owner")
    actions.add_argument("--overdue", action="store_true")
    actions.add_argument("--on")
    actions.set_defaults(handler=_actions)

    action_assign = sub.add_parser("action-assign", help="own an action")
    action_assign.add_argument("action")
    action_assign.add_argument("--owner", required=True)
    action_assign.add_argument("--on")
    action_assign.set_defaults(handler=_action_assign)

    action_close = sub.add_parser("action-close", help="close with evidence")
    action_close.add_argument("action")
    action_close.add_argument("--evidence", required=True)
    action_close.add_argument("--on")
    action_close.set_defaults(handler=_action_close)

    due = sub.add_parser("due", help="routes due, unwalked, actions overdue")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="patrol totals and compliance")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
