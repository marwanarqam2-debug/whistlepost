"""CLI handlers for fitness-to-run exams."""

from __future__ import annotations

import argparse
from typing import Any

from . import ftr
from .errors import ValidationError
from .store import Store
from .values import parse_date, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _parse_items(raw: list[str] | None, what: str) -> dict[str, str]:
    parsed: dict[str, str] = {}
    for entry in raw or []:
        if "=" not in entry:
            raise ValidationError(f"{what} entries look like item=value, got {entry!r}")
        item, value = entry.split("=", 1)
        parsed[item.strip()] = value.strip()
    return parsed


def _exam(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    checklist = ftr.CHECKLISTS
    if args.locomotive:
        from .stock import get_locomotive

        asset_type = str(get_locomotive(store, args.locomotive)["kind"])
    else:
        from .stock import get_vehicle

        asset_type = str(get_vehicle(store, args.vehicle)["kind"])
    items = {item: "ok" for item in checklist[asset_type][0]}
    items.update(_parse_items(args.item, "--item"))
    return ftr.record_exam(
        store,
        args.actor,
        examiner_ref=args.by,
        items=items,
        item_notes=_parse_items(args.note, "--note"),
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        exam_type=args.type,
        exam_min=parse_time_minutes(args.at) if args.at else 6 * 60,
        on=_on(args),
        notes=args.notes or "",
    )


def _checklist(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    if args.kind not in ftr.CHECKLISTS:
        raise ValidationError(
            f"kind must be one of {', '.join(sorted(ftr.CHECKLISTS))}"
        )
    items, safety = ftr.CHECKLISTS[args.kind]
    return {"kind": args.kind, "items": list(items), "safety_items": list(safety)}


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ftr.check_ftr(
        store,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        on=_on(args),
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ftr.ftr_due(store, on=_on(args))
    return {"due": rows, "count": len(rows)}


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ftr.list_exams(
        store,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        on=_on(args),
        result=args.result,
    )
    return {"exams": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ftr.ftr_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("ftr", help="fitness-to-run exams")
    sub = cmd.add_subparsers(dest="ftr_command", required=True)

    exam = sub.add_parser("exam", help="record an FTR exam (all items ok unless set)")
    group = exam.add_mutually_exclusive_group(required=True)
    group.add_argument("--locomotive")
    group.add_argument("--vehicle")
    exam.add_argument("--by", required=True, help="examiner (fitter) code")
    exam.add_argument("--type", choices=ftr.EXAM_TYPES, default="daily")
    exam.add_argument("--at", help="exam time HH:MM")
    exam.add_argument("--on")
    exam.add_argument(
        "--item",
        action="append",
        help="item=result for items not ok, e.g. brakes=fail",
    )
    exam.add_argument("--note", action="append", help="item=note for non-ok items")
    exam.add_argument("--notes")
    exam.set_defaults(handler=_exam)

    checklist = sub.add_parser("checklist", help="the checklist for an asset kind")
    checklist.add_argument("kind")
    checklist.set_defaults(handler=_checklist)

    check = sub.add_parser("check", help="is this asset covered today, and why not")
    group = check.add_mutually_exclusive_group(required=True)
    group.add_argument("--locomotive")
    group.add_argument("--vehicle")
    check.add_argument("--on")
    check.set_defaults(handler=_check)

    due = sub.add_parser("due", help="operational stock with no cover today")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    listing = sub.add_parser("list", help="the exam book")
    listing.add_argument("--locomotive")
    listing.add_argument("--vehicle")
    listing.add_argument("--on")
    listing.add_argument("--result", choices=("pass", "conditional", "fail"))
    listing.set_defaults(handler=_list)

    report = sub.add_parser("report", help="pass rates and failing items")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
