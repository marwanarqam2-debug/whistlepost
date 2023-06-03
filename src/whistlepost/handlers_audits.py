"""CLI handlers for the safety audit programme."""

from __future__ import annotations

import argparse
from typing import Any

from . import audits
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _schedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.schedule_audit(
        store,
        args.actor,
        title=args.title,
        area=args.area,
        scheduled_on=parse_date(args.on),
        auditor_ref=args.auditor,
    )


def _start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.start_audit(store, args.actor, args.audit)


def _finding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.raise_finding(
        store,
        args.actor,
        args.audit,
        title=args.title,
        severity=args.severity,
        evidence=args.evidence,
        owner_ref=args.owner,
        action=args.action or "",
        due_on=parse_date(args.due) if args.due else None,
        incident_id=args.incident,
        defect_id=args.defect,
        on=optional_on(args),
    )


def _agree(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.agree_action(
        store,
        args.actor,
        args.audit,
        args.finding,
        owner_ref=args.owner,
        action=args.action,
        due_on=parse_date(args.due),
        on=optional_on(args),
    )


def _close_finding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.close_finding(
        store,
        args.actor,
        args.audit,
        args.finding,
        note=args.note,
        on=optional_on(args),
    )


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.complete_audit(
        store,
        args.actor,
        args.audit,
        summary=args.summary,
        on=optional_on(args),
        repeat_months=args.repeat_months,
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.cancel_audit(store, args.actor, args.audit, note=args.note)


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.show(store, args.audit, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = audits.list_audits(store, status=args.status, area=args.area)
    return {"audits": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.due_findings(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return audits.programme_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
        on=optional_on(args),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("safety-audit", help="safety audit programme")
    sub = cmd.add_subparsers(dest="audit_command", required=True)

    schedule = sub.add_parser("schedule", help="schedule an audit")
    schedule.add_argument("title")
    schedule.add_argument("--area", required=True)
    schedule.add_argument("--on", required=True)
    schedule.add_argument("--auditor", required=True)
    schedule.set_defaults(handler=_schedule)

    start = sub.add_parser("start", help="start a planned audit")
    start.add_argument("audit")
    start.set_defaults(handler=_start)

    finding = sub.add_parser("finding", help="raise a finding")
    finding.add_argument("audit")
    finding.add_argument("title")
    finding.add_argument("--severity", required=True)
    finding.add_argument("--evidence", required=True)
    finding.add_argument("--owner")
    finding.add_argument("--action")
    finding.add_argument("--due")
    finding.add_argument("--incident", type=int)
    finding.add_argument("--defect", type=int)
    finding.add_argument("--on")
    finding.set_defaults(handler=_finding)

    agree = sub.add_parser("agree", help="agree a corrective action")
    agree.add_argument("audit")
    agree.add_argument("finding", type=int)
    agree.add_argument("--owner", required=True)
    agree.add_argument("--action", required=True)
    agree.add_argument("--due", required=True)
    agree.add_argument("--on")
    agree.set_defaults(handler=_agree)

    close = sub.add_parser("close-finding", help="close a finding")
    close.add_argument("audit")
    close.add_argument("finding", type=int)
    close.add_argument("--note", required=True)
    close.add_argument("--on")
    close.set_defaults(handler=_close_finding)

    complete = sub.add_parser("complete", help="complete an audit")
    complete.add_argument("audit")
    complete.add_argument("--summary", required=True)
    complete.add_argument("--on")
    complete.add_argument("--repeat-months", type=int)
    complete.set_defaults(handler=_complete)

    cancel = sub.add_parser("cancel", help="cancel an audit")
    cancel.add_argument("audit")
    cancel.add_argument("--note", required=True)
    cancel.set_defaults(handler=_cancel)

    show = sub.add_parser("show", help="show one audit")
    show.add_argument("audit")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="list audits")
    listing.add_argument("--status")
    listing.add_argument("--area")
    listing.set_defaults(handler=_list)

    due = sub.add_parser("due", help="overdue corrective actions")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="audit programme report")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.add_argument("--on")
    report.set_defaults(handler=_report)
