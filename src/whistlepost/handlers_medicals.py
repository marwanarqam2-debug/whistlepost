"""CLI handlers for crew medicals."""

from __future__ import annotations

import argparse
from typing import Any

from . import medicals
from .crew import ROLES
from .store import Store
from .values import parse_date


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return medicals.record_exam(
        store,
        args.actor,
        person_ref=args.person,
        kind=args.kind,
        examiner=args.examiner,
        examined_on=parse_date(args.examined),
        result=args.result,
        valid_months=args.valid_months,
        restrictions=args.restriction or [],
        reason=args.reason or "",
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return medicals.medical_status(store, args.person, on=_on(args), role=args.role)


def _check_service(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return medicals.service_medical_check(store, args.service, on=_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = medicals.list_exams(
        store, person_ref=args.person, result=args.result, on=_on(args)
    )
    return {"exams": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return medicals.medicals_due(store, on=_on(args), within_days=args.within_days)


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return medicals.medicals_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("medical", help="crew medical examinations")
    sub = cmd.add_subparsers(dest="medical_command", required=True)

    record = sub.add_parser("record", help="record a medical examination")
    record.add_argument("person")
    record.add_argument("--kind", choices=medicals.EXAM_KINDS, required=True)
    record.add_argument("--examiner", required=True)
    record.add_argument("--examined", required=True)
    record.add_argument("--result", choices=medicals.RESULTS, required=True)
    record.add_argument("--valid-months", type=int)
    record.add_argument("--restriction", action="append", choices=medicals.RESTRICTIONS)
    record.add_argument("--reason", help="required when unfit")
    record.set_defaults(handler=_record)

    status = sub.add_parser("status", help="may this person work, and under what?")
    status.add_argument("person")
    status.add_argument("--role", choices=ROLES)
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    check = sub.add_parser(
        "check-service", help="the rostered crew against the medical book"
    )
    check.add_argument("service")
    check.add_argument("--on", help="service date when the code repeats")
    check.set_defaults(handler=_check_service)

    listing = sub.add_parser("list", help="the medical book")
    listing.add_argument("--person")
    listing.add_argument("--result", choices=medicals.RESULTS)
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    due = sub.add_parser("due", help="expiring, unfit and missing medicals")
    due.add_argument("--on")
    due.add_argument("--within-days", type=int, default=90)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="examinations and outcomes")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
