"""CLI handlers for boiler water treatment."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import waterchem
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store


def _tenths(text: str, what: str) -> int:
    try:
        value = Decimal(text)
    except InvalidOperation:
        raise ValidationError(f"{what} must be a number: {text!r}") from None
    tenths = value * 10
    if tenths != tenths.to_integral_value():
        raise ValidationError(f"{what} is given to one decimal place: {text!r}")
    return int(tenths)


def _sample(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waterchem.record_sample(
        store,
        args.actor,
        args.locomotive,
        sampled_by_ref=args.by,
        ph_tenths=_tenths(args.ph, "pH"),
        alkalinity_tenths=_tenths(args.alkalinity, "alkalinity"),
        hardness_ppm=args.hardness,
        tds_ppm=args.tds,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _treat(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waterchem.record_treatment(
        store,
        args.actor,
        args.action,
        kind=args.kind,
        person_ref=args.by,
        quantity_ml=args.quantity_ml,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _samples(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = waterchem.list_samples(
        store, locomotive_ref=args.locomotive, limit=args.limit
    )
    return {"samples": rows, "count": len(rows)}


def _actions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = waterchem.list_actions(store, status=args.status)
    return {"actions": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return waterchem.waterchem_report(
        store, on=optional_on(args), interval_days=args.interval_days
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "waterchem", help="boiler water samples, treatment and actions"
    )
    sub = cmd.add_subparsers(dest="waterchem_command", required=True)

    sample = sub.add_parser("sample", help="record a boiler water sample")
    sample.add_argument("locomotive")
    sample.add_argument("--by", required=True)
    sample.add_argument("--ph", required=True)
    sample.add_argument("--alkalinity", required=True, help="ppm")
    sample.add_argument("--hardness", type=int, required=True, help="ppm")
    sample.add_argument("--tds", type=int, required=True, help="ppm")
    sample.add_argument("--on")
    sample.add_argument("--notes")
    sample.set_defaults(handler=_sample)

    treat = sub.add_parser("treat", help="dose/blowdown/washout an open action")
    treat.add_argument("action")
    treat.add_argument("--kind", choices=waterchem.ACTION_KINDS, required=True)
    treat.add_argument("--by", required=True)
    treat.add_argument("--quantity-ml", type=int, default=0)
    treat.add_argument("--on")
    treat.add_argument("--notes")
    treat.set_defaults(handler=_treat)

    samples = sub.add_parser("samples", help="samples, newest first")
    samples.add_argument("--locomotive")
    samples.add_argument("--limit", type=int, default=100)
    samples.set_defaults(handler=_samples)

    actions = sub.add_parser("actions", help="treatment actions")
    actions.add_argument("--status", choices=("open", "closed"))
    actions.set_defaults(handler=_actions)

    report = sub.add_parser(
        "report", help="open actions, overdue samples, in-spec rate"
    )
    report.add_argument("--on")
    report.add_argument(
        "--interval-days", type=int, default=waterchem.DEFAULT_INTERVAL_DAYS
    )
    report.set_defaults(handler=_report)
