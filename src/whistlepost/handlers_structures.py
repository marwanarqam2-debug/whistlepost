"""CLI handlers for structures and their examinations."""

from __future__ import annotations

import argparse
from typing import Any

from . import structures
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_tonnes_kg


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.add_structure(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        kind=args.kind,
        section_ref=args.section,
        station_ref=args.station,
        milepost_m=args.milepost,
        span_m=args.span or 0,
        max_axle_kg=parse_tonnes_kg(args.max_axle),
        speed_cap_kmh=args.speed_cap,
        watercourse=args.watercourse,
        scour_risk=args.scour_risk or "none",
        built_year=args.built_year,
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.set_status(
        store,
        args.actor,
        args.structure,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _exam(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.record_exam(
        store,
        args.actor,
        args.structure,
        kind=args.kind,
        examiner_ref=args.examiner,
        condition=args.condition,
        on=optional_on(args),
        note=args.note or "",
    )


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.raise_defect(
        store,
        args.actor,
        args.structure,
        severity=args.severity,
        category=args.category,
        description=args.description,
        reported_by_ref=args.by,
        exam_ref=args.exam,
        on=optional_on(args),
    )


def _plan_work(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.plan_work(
        store,
        args.actor,
        args.structure,
        description=args.description,
        planned_on=parse_date(args.planned),
        defect_ref=args.defect,
        lead_ref=args.lead,
        contractor=args.contractor or "",
    )


def _complete_work(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.complete_work(
        store,
        args.actor,
        args.work,
        completed_by_ref=args.by,
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        on=optional_on(args),
        note=args.note or "",
    )


def _cancel_work(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.cancel_work(store, args.actor, args.work, note=args.note)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = structures.list_structures(
        store,
        kind=args.kind,
        status=args.status,
        section_ref=args.section,
        on=optional_on(args),
    )
    return {"structures": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.show_structure(store, args.structure, on=optional_on(args))


def _limits(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.section_limits(store, args.section, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return structures.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "structure", help="bridges, tunnels, culverts and walls"
    )
    sub = cmd.add_subparsers(dest="structure_command", required=True)

    add = sub.add_parser("add", help="register a structure")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", required=True)
    add.add_argument("--section")
    add.add_argument("--station")
    add.add_argument("--milepost", type=int, required=True, help="metres")
    add.add_argument("--span", type=int, help="metres")
    add.add_argument("--max-axle", required=True, help="tonnes")
    add.add_argument("--speed-cap", type=int, help="km/h")
    add.add_argument("--watercourse", action="store_true")
    add.add_argument("--scour-risk")
    add.add_argument("--built-year", type=int)
    add.add_argument("--on", help="registration date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="close or reopen a structure")
    status.add_argument("structure")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    exam = sub.add_parser("exam", help="record a general/principal/scour exam")
    exam.add_argument("structure")
    exam.add_argument("--kind", required=True)
    exam.add_argument("--examiner", required=True)
    exam.add_argument("--condition", type=int, required=True, help="1-5")
    exam.add_argument("--on")
    exam.add_argument("--note")
    exam.set_defaults(handler=_exam)

    defect = sub.add_parser("defect", help="raise a defect against a structure")
    defect.add_argument("structure")
    defect.add_argument("--severity", required=True)
    defect.add_argument("--category", required=True)
    defect.add_argument("--description", required=True)
    defect.add_argument("--by", required=True)
    defect.add_argument("--exam")
    defect.add_argument("--on")
    defect.set_defaults(handler=_defect)

    plan = sub.add_parser("plan-work", help="plan remedial works")
    plan.add_argument("structure")
    plan.add_argument("--description", required=True)
    plan.add_argument("--planned", required=True)
    plan.add_argument("--defect")
    plan.add_argument("--lead")
    plan.add_argument("--contractor")
    plan.set_defaults(handler=_plan_work)

    complete = sub.add_parser("complete-work", help="complete remedial works")
    complete.add_argument("work")
    complete.add_argument("--by", required=True)
    complete.add_argument("--cost")
    complete.add_argument("--on")
    complete.add_argument("--note")
    complete.set_defaults(handler=_complete_work)

    cancel = sub.add_parser("cancel-work", help="cancel planned works")
    cancel.add_argument("work")
    cancel.add_argument("--note", required=True)
    cancel.set_defaults(handler=_cancel_work)

    listing = sub.add_parser("list", help="list structures")
    listing.add_argument("--kind")
    listing.add_argument("--status")
    listing.add_argument("--section")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one structure")
    show.add_argument("structure")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    limits = sub.add_parser("limits", help="effective limits over a section")
    limits.add_argument("section")
    limits.add_argument("--on")
    limits.set_defaults(handler=_limits)

    due = sub.add_parser("due", help="overdue exams, defects, restrictions")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="structure totals and spend")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
