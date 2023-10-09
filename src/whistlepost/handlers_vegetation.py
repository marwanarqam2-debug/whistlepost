"""CLI handlers for lineside vegetation."""

from __future__ import annotations

import argparse
from typing import Any

from . import vegetation
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.add_zone(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        section_ref=args.section,
        from_m=args.from_m,
        to_m=args.to_m,
        side=args.side or "both",
        habitat=args.habitat or "lineside",
        leaf_fall_risk=args.leaf_risk or "low",
        protected_species=args.protected,
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.set_zone_status(
        store, args.actor, args.zone, args.status, on=optional_on(args)
    )


def _survey(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.record_survey(
        store,
        args.actor,
        args.zone,
        surveyor_ref=args.by,
        clearance_mm=args.clearance_mm,
        sighting_obstructed=args.sighting_obstructed,
        hazardous_trees=args.hazardous_trees or 0,
        on=optional_on(args),
        note=args.note or "",
    )


def _plan_work(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.plan_work(
        store,
        args.actor,
        args.zone,
        kind=args.kind,
        description=args.description,
        planned_on=parse_date(args.planned),
        lead_ref=args.lead,
        contractor=args.contractor or "",
        nesting_check_by_ref=args.nesting_check_by,
        survey_ref=args.survey,
    )


def _complete_work(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.complete_work(
        store,
        args.actor,
        args.work,
        completed_by_ref=args.by,
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        on=optional_on(args),
        note=args.note or "",
    )


def _cancel_work(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.cancel_work(store, args.actor, args.work, note=args.note)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = vegetation.list_zones(
        store,
        section_ref=args.section,
        status=args.status,
        on=optional_on(args),
    )
    return {"zones": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.show_zone(store, args.zone, on=optional_on(args))


def _leaf_risk(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.section_leaf_risk(store, args.section, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return vegetation.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("vegetation", help="lineside vegetation")
    sub = cmd.add_subparsers(dest="vegetation_command", required=True)

    add = sub.add_parser("add-zone", help="register a vegetation zone")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--section", required=True)
    add.add_argument(
        "--from", dest="from_m", type=int, required=True, help="chainage metres"
    )
    add.add_argument(
        "--to", dest="to_m", type=int, required=True, help="chainage metres"
    )
    add.add_argument("--side")
    add.add_argument("--habitat")
    add.add_argument("--leaf-risk")
    add.add_argument("--protected", action="store_true")
    add.add_argument("--on", help="registration date")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="retire or reactivate a zone")
    status.add_argument("zone")
    status.add_argument("status")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    survey = sub.add_parser("survey", help="record a vegetation survey")
    survey.add_argument("zone")
    survey.add_argument("--by", required=True)
    survey.add_argument("--clearance-mm", type=int, required=True)
    survey.add_argument("--sighting-obstructed", action="store_true")
    survey.add_argument("--hazardous-trees", type=int)
    survey.add_argument("--on")
    survey.add_argument("--note")
    survey.set_defaults(handler=_survey)

    plan = sub.add_parser("plan-work", help="plan clearance work")
    plan.add_argument("zone")
    plan.add_argument("--kind", required=True)
    plan.add_argument("--description", required=True)
    plan.add_argument("--planned", required=True)
    plan.add_argument("--lead")
    plan.add_argument("--contractor")
    plan.add_argument("--nesting-check-by")
    plan.add_argument("--survey")
    plan.set_defaults(handler=_plan_work)

    complete = sub.add_parser("complete-work", help="complete clearance work")
    complete.add_argument("work")
    complete.add_argument("--by", required=True)
    complete.add_argument("--cost")
    complete.add_argument("--on")
    complete.add_argument("--note")
    complete.set_defaults(handler=_complete_work)

    cancel = sub.add_parser("cancel-work", help="cancel planned work")
    cancel.add_argument("work")
    cancel.add_argument("--note", required=True)
    cancel.set_defaults(handler=_cancel_work)

    listing = sub.add_parser("list", help="list vegetation zones")
    listing.add_argument("--section")
    listing.add_argument("--status")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one zone")
    show.add_argument("zone")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    leaf = sub.add_parser("leaf-risk", help="leaf-fall risk over a section")
    leaf.add_argument("section")
    leaf.add_argument("--on")
    leaf.set_defaults(handler=_leaf_risk)

    due = sub.add_parser("due", help="overdue surveys, infringements, hazards")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="vegetation totals and spend")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
