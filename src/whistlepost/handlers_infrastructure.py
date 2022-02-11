"""CLI handlers for inspections, findings and possessions."""

from __future__ import annotations

import argparse
from typing import Any

from . import infrastructure as infra
from .store import Store
from .values import parse_date, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _inspection_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "inspection": infra.record_inspection(
            store,
            args.actor,
            kind=args.kind,
            result=args.result,
            section=args.section,
            station=args.station,
            inspected_on=_on(args),
            next_due=parse_date(args.next_due) if args.next_due else None,
            notes=args.notes or "",
        )
    }


def _inspection_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "inspections": infra.list_inspections(store, kind=args.kind, result=args.result)
    }


def _inspection_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"inspection": infra.show_inspection(store, args.id)}


def _inspection_due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"due": infra.due_inspections(store, on=_on(args))}


def _finding_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "finding": infra.add_finding(
            store,
            args.actor,
            args.inspection,
            title=args.title,
            severity=args.severity,
            due_on=parse_date(args.due) if args.due else None,
        )
    }


def _finding_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "findings": infra.list_findings(
            store,
            status=args.status,
            severity=args.severity,
            overdue_on=parse_date(args.overdue_on) if args.overdue_on else None,
        )
    }


def _finding_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "finding": infra.close_finding(
            store, args.actor, args.id, closure=args.closure, on=_on(args)
        )
    }


def _possession_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "possession": infra.plan_possession(
            store,
            args.actor,
            section=args.section,
            on=parse_date(args.on),
            starts_min=parse_time_minutes(args.starts),
            ends_min=parse_time_minutes(args.ends),
            reason=args.reason,
        )
    }


def _possession_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "possessions": infra.list_possessions(store, on=_on(args), status=args.status)
    }


def _possession_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "possession": infra.set_possession_status(
            store, args.actor, args.id, args.status
        )
    }


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"infrastructure": infra.infrastructure_report(store, on=_on(args))}


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    inspection = subparsers.add_parser("inspection", help="permanent-way inspections")
    isub = inspection.add_subparsers(dest="inspection_command", required=True)

    record = isub.add_parser("record", help="record an inspection")
    record.add_argument("--kind", choices=infra.INSPECTION_KINDS, required=True)
    record.add_argument("--result", choices=infra.RESULTS, required=True)
    record.add_argument("--section")
    record.add_argument("--station")
    record.add_argument("--on", help="inspected date YYYY-MM-DD")
    record.add_argument("--next-due", help="override the default cycle")
    record.add_argument("--notes")
    record.set_defaults(handler=_inspection_record)

    listing = isub.add_parser("list", help="list inspections")
    listing.add_argument("--kind", choices=infra.INSPECTION_KINDS)
    listing.add_argument("--result", choices=infra.RESULTS)
    listing.set_defaults(handler=_inspection_list)

    show = isub.add_parser("show", help="show one inspection with findings")
    show.add_argument("id", type=int)
    show.set_defaults(handler=_inspection_show)

    due = isub.add_parser("due", help="inspections due or never done")
    due.add_argument("--on", help="as-of date YYYY-MM-DD")
    due.set_defaults(handler=_inspection_due)

    finding = subparsers.add_parser("finding", help="inspection findings")
    fsub = finding.add_subparsers(dest="finding_command", required=True)

    add = fsub.add_parser("add", help="add a finding to an inspection")
    add.add_argument("inspection", type=int)
    add.add_argument("title")
    add.add_argument("--severity", choices=infra.SEVERITIES, required=True)
    add.add_argument("--due", help="due date (default by severity)")
    add.set_defaults(handler=_finding_add)

    flist = fsub.add_parser("list", help="list findings")
    flist.add_argument("--status", choices=("open", "closed"))
    flist.add_argument("--severity", choices=infra.SEVERITIES)
    flist.add_argument("--overdue-on")
    flist.set_defaults(handler=_finding_list)

    close = fsub.add_parser("close", help="close a finding")
    close.add_argument("id", type=int)
    close.add_argument("--closure", required=True)
    close.add_argument("--on")
    close.set_defaults(handler=_finding_close)

    possession = subparsers.add_parser("possession", help="engineering possessions")
    psub = possession.add_subparsers(dest="possession_command", required=True)

    plan = psub.add_parser("plan", help="plan a possession of a section")
    plan.add_argument("section")
    plan.add_argument("--on", required=True, help="date YYYY-MM-DD")
    plan.add_argument("--starts", required=True, help="HH:MM")
    plan.add_argument("--ends", required=True, help="HH:MM")
    plan.add_argument("--reason", required=True)
    plan.set_defaults(handler=_possession_plan)

    plist = psub.add_parser("list", help="list possessions")
    plist.add_argument("--on")
    plist.add_argument("--status", choices=sorted(infra.POSSESSION_STATUSES))
    plist.set_defaults(handler=_possession_list)

    status = psub.add_parser("status", help="active/completed/cancelled")
    status.add_argument("id", type=int)
    status.add_argument("status", choices=sorted(infra.POSSESSION_STATUSES))
    status.set_defaults(handler=_possession_status)

    report = psub.add_parser("report", help="infrastructure summary")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
