"""CLI handlers for brake continuity and leakage tests."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import braketests
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store


def _deci(text: str, what: str) -> int:
    """Exact deci-inches from a one-decimal inHg argument."""
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValidationError(f"{what} must be a number of inHg: {text!r}") from None
    deci = value * 10
    if deci != deci.to_integral_value():
        raise ValidationError(f"{what} is given to one decimal place: {text!r}")
    return int(deci)


def _vehicle_check(text: str) -> dict[str, Any]:
    """``NUMBER:PISTON_MM:CYLINDER:HANDBRAKE`` with ok/fail flags."""
    parts = text.split(":")
    if len(parts) != 4:
        raise ValidationError(
            "vehicle check is NUMBER:PISTON_MM:ok|fail:ok|fail," f" got {text!r}"
        )
    number, piston, cylinder, handbrake = parts
    for flag in (cylinder, handbrake):
        if flag not in ("ok", "fail"):
            raise ValidationError(f"vehicle flags are ok or fail: {text!r}")
    try:
        piston_mm = int(piston)
    except ValueError:
        raise ValidationError(f"piston travel is whole millimetres: {text!r}") from None
    return {
        "vehicle": number,
        "piston_travel_mm": piston_mm,
        "cylinder_ok": cylinder == "ok",
        "handbrake_ok": handbrake == "ok",
    }


def _record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return braketests.record_test(
        store,
        args.actor,
        args.locomotive,
        tester_ref=args.tester,
        kind=args.kind,
        vehicles_count=args.vehicles,
        created_deci=_deci(args.created, "created vacuum"),
        held_deci=_deci(args.held, "held vacuum"),
        held_minutes=args.held_minutes,
        vehicle_checks=[_vehicle_check(v) for v in args.vehicle or []],
        on=optional_on(args),
        notes=args.notes or "",
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = braketests.list_tests(
        store,
        locomotive_ref=args.locomotive,
        result=args.result,
        limit=args.limit,
    )
    return {"tests": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return braketests.show_test(store, args.test)


def _restrictions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = braketests.list_restrictions(store, status=args.status)
    return {"restrictions": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return braketests.braketest_report(
        store, on=optional_on(args), validity_days=args.validity_days
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "braketest", help="brake continuity/leakage tests and restrictions"
    )
    sub = cmd.add_subparsers(dest="braketest_command", required=True)

    record = sub.add_parser("record", help="record a brake test (verdict derived)")
    record.add_argument("locomotive")
    record.add_argument("--tester", required=True)
    record.add_argument("--kind", choices=braketests.TEST_KINDS, required=True)
    record.add_argument("--vehicles", type=int, required=True)
    record.add_argument("--created", required=True, help="vacuum created, inHg")
    record.add_argument("--held", required=True, help="vacuum after hold, inHg")
    record.add_argument("--held-minutes", type=int, required=True)
    record.add_argument(
        "--vehicle",
        action="append",
        help="NUMBER:PISTON_MM:ok|fail:ok|fail (repeat per vehicle)",
    )
    record.add_argument("--on")
    record.add_argument("--notes")
    record.set_defaults(handler=_record)

    listing = sub.add_parser("list", help="brake tests, newest first")
    listing.add_argument("--locomotive")
    listing.add_argument("--result", choices=braketests.RESULTS)
    listing.add_argument("--limit", type=int, default=100)
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="one brake test with its vehicles")
    show.add_argument("test")
    show.set_defaults(handler=_show)

    restrictions = sub.add_parser("restrictions", help="locomotive restrictions")
    restrictions.add_argument("--status", choices=("active", "lifted"))
    restrictions.set_defaults(handler=_restrictions)

    report = sub.add_parser(
        "report", help="restricted, stale and retest-awaiting locomotives"
    )
    report.add_argument("--on")
    report.add_argument(
        "--validity-days", type=int, default=braketests.DEFAULT_VALIDITY_DAYS
    )
    report.set_defaults(handler=_report)
