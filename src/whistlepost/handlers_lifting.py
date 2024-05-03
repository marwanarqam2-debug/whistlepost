"""CLI handlers for the lifting book."""

from __future__ import annotations

import argparse
from typing import Any

from . import lifting
from .handler_helpers import optional_on
from .store import Store


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.add_equipment(
        store,
        args.actor,
        code=args.code,
        kind=args.kind,
        station_ref=args.station,
        swl_kg=args.swl_kg,
        rated_radius_m=args.rated_radius_m,
        max_radius_m=args.max_radius_m,
        serial=args.serial or "",
        registered_on=optional_on(args),
    )


def _status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.set_status(
        store,
        args.actor,
        args.equipment,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _exam(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.record_exam(
        store,
        args.actor,
        args.equipment,
        by_ref=args.by,
        result=args.result,
        on=optional_on(args),
        note=args.note or "",
    )


def _defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.report_defect(
        store,
        args.actor,
        args.equipment,
        severity=args.severity,
        description=args.description,
        by_ref=args.by,
        on=optional_on(args),
    )


def _remedy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.remedy_defect(
        store,
        args.actor,
        args.defect,
        by_ref=args.by,
        remedy_note=args.note,
        cost_cents=args.cost_cents or 0,
        on=optional_on(args),
    )


def _plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.plan_lift(
        store,
        args.actor,
        args.equipment,
        load_description=args.load,
        load_kg=args.load_kg,
        appointed_ref=args.appointed,
        operator_ref=args.operator,
        planned_on=optional_on(args),
        radius_m=args.radius_m,
        plan_ref=args.plan_ref or "",
        tandem_ref=args.tandem_with,
        second_radius_m=args.second_radius_m,
    )


def _finish(outcome: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return lifting.finish_lift(
            store,
            args.actor,
            args.lift,
            outcome,
            on=optional_on(args),
            reason=args.reason or "",
        )

    return handler


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = lifting.list_equipment(
        store,
        status=args.status,
        kind=args.kind,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"equipment": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.show_equipment(store, args.equipment, on=optional_on(args))


def _lifts(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = lifting.list_lifts(store, status=args.status, equipment_ref=args.equipment)
    return {"lifts": rows, "count": len(rows)}


def _lift(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.show_lift(store, args.lift)


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return lifting.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "lifting", help="lifting equipment, examinations and lifts"
    )
    sub = cmd.add_subparsers(dest="lifting_command", required=True)

    add = sub.add_parser("add", help="register lifting equipment")
    add.add_argument("code")
    add.add_argument(
        "--kind",
        required=True,
        help="mobile_crane, gantry, jib_crane, chain_block, sling, shackle",
    )
    add.add_argument("--station", required=True)
    add.add_argument("--swl-kg", type=int, required=True)
    add.add_argument("--rated-radius-m", type=int)
    add.add_argument("--max-radius-m", type=int)
    add.add_argument("--serial")
    add.add_argument("--on")
    add.set_defaults(handler=_add)

    status = sub.add_parser("status", help="withdraw equipment")
    status.add_argument("equipment")
    status.add_argument("status")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_status)

    exam = sub.add_parser("exam", help="record a thorough examination")
    exam.add_argument("equipment")
    exam.add_argument("--by", required=True)
    exam.add_argument("--result", required=True, help="pass or fail")
    exam.add_argument("--note")
    exam.add_argument("--on")
    exam.set_defaults(handler=_exam)

    defect = sub.add_parser("defect", help="report a defect")
    defect.add_argument("equipment")
    defect.add_argument("--severity", required=True)
    defect.add_argument("--description", required=True)
    defect.add_argument("--by", required=True)
    defect.add_argument("--on")
    defect.set_defaults(handler=_defect)

    remedy = sub.add_parser("remedy", help="remedy a defect")
    remedy.add_argument("defect")
    remedy.add_argument("--by", required=True)
    remedy.add_argument("--note", required=True)
    remedy.add_argument("--cost-cents", type=int)
    remedy.add_argument("--on")
    remedy.set_defaults(handler=_remedy)

    plan = sub.add_parser("plan", help="plan a lift")
    plan.add_argument("equipment")
    plan.add_argument("--load", required=True, help="what is being lifted")
    plan.add_argument("--load-kg", type=int, required=True)
    plan.add_argument("--appointed", required=True)
    plan.add_argument("--operator", required=True)
    plan.add_argument("--radius-m", type=int)
    plan.add_argument("--plan-ref")
    plan.add_argument("--tandem-with")
    plan.add_argument("--second-radius-m", type=int)
    plan.add_argument("--on", help="planned day")
    plan.set_defaults(handler=_plan)

    for outcome, help_text in (
        ("complete", "record a lift completed"),
        ("abort", "record a lift aborted, with a reason"),
        ("cancel", "cancel a planned lift, with a reason"),
    ):
        finish = sub.add_parser(outcome, help=help_text)
        finish.add_argument("lift")
        finish.add_argument("--reason")
        finish.add_argument("--on")
        finish.set_defaults(
            handler=_finish(
                {"complete": "completed", "abort": "aborted"}.get(outcome, "cancelled")
            )
        )

    listing = sub.add_parser("list", help="list lifting equipment")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one item and its history")
    show.add_argument("equipment")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    lifts = sub.add_parser("lifts", help="list lifts")
    lifts.add_argument("--status")
    lifts.add_argument("--equipment")
    lifts.set_defaults(handler=_lifts)

    lift = sub.add_parser("lift", help="show one lift")
    lift.add_argument("lift")
    lift.set_defaults(handler=_lift)

    due = sub.add_parser("due", help="unfit kit, exams due, stale lifts")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="lifting totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
