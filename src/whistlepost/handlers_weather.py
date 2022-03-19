"""CLI handlers for weather observations and restrictions."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import weather
from .errors import ValidationError
from .store import Store
from .values import parse_date, parse_time_minutes


def _tenths(text: str | None, *, what: str) -> int | None:
    """Parse a one-decimal measurement into integer tenths."""
    if text is None:
        return None
    try:
        value = Decimal(text.strip()) * 10
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid {what}: {text!r}") from exc
    if not value.is_finite() or value != value.to_integral_value():
        raise ValidationError(f"{what} is finer than 0.1: {text!r}")
    return int(value)


def _observe(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "observation": weather.record_observation(
            store,
            args.actor,
            condition=args.condition,
            observed_on=parse_date(args.date),
            observed_min=parse_time_minutes(args.time),
            station=args.station,
            section=args.section,
            temperature_c_x10=_tenths(args.temperature, what="temperature"),
            wind_kmh=args.wind,
            visibility_m=args.visibility,
            rainfall_mm_x10=_tenths(args.rainfall, what="rainfall"),
            notes=args.notes or "",
        )
    }


def _observations(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "observations": weather.list_observations(
            store,
            condition=args.condition,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _impose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "restriction": weather.impose_restriction(
            store,
            args.actor,
            starts_on=parse_date(args.from_date),
            starts_min=parse_time_minutes(args.from_time),
            ends_on=parse_date(args.to_date),
            ends_min=parse_time_minutes(args.to_time),
            section=args.section,
            observation=args.observation,
            cause=args.cause,
            kind="closure" if args.closure else None,
            max_speed_kmh=args.max_speed,
            reason=args.reason or "",
        )
    }


def _restrictions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "restrictions": weather.list_restrictions(
            store,
            status=args.status,
            section=args.section,
            on=parse_date(args.on) if args.on else None,
        )
    }


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"restriction": weather.show_restriction(store, args.ref)}


def _lift(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "restriction": weather.lift_restriction(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.date),
            minute=parse_time_minutes(args.time),
            reason=args.reason,
        )
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "restriction": weather.cancel_restriction(
            store,
            args.actor,
            args.ref,
            on=parse_date(args.date),
            minute=parse_time_minutes(args.time),
            reason=args.reason,
        )
    }


def _sweep(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "expired": weather.expire_restrictions(
            store,
            args.actor,
            on=parse_date(args.date),
            minute=parse_time_minutes(args.time),
        )
    }


def _service_check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "service": args.service,
        "warnings": weather.service_warnings(
            store, args.service, on=parse_date(args.on) if args.on else None
        ),
    }


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "weather": weather.weather_report(
            store,
            from_date=parse_date(args.from_date),
            to_date=parse_date(args.to_date),
        )
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("weather", help="weather and speed restrictions")
    sub = cmd.add_subparsers(dest="weather_command", required=True)

    observe = sub.add_parser("observe", help="record a weather observation")
    observe.add_argument("--condition", choices=weather.CONDITIONS, required=True)
    observe.add_argument("--date", required=True)
    observe.add_argument("--time", required=True)
    observe.add_argument("--station")
    observe.add_argument("--section")
    observe.add_argument("--temperature", help="degrees C, e.g. 36.5")
    observe.add_argument("--wind", type=int, help="wind km/h")
    observe.add_argument("--visibility", type=int, help="visibility metres")
    observe.add_argument("--rainfall", help="rainfall mm, e.g. 42.0")
    observe.add_argument("--notes")
    observe.set_defaults(handler=_observe)

    observations = sub.add_parser("observations", help="list observations")
    observations.add_argument("--condition", choices=weather.CONDITIONS)
    observations.add_argument("--on")
    observations.set_defaults(handler=_observations)

    impose = sub.add_parser("impose", help="impose a cap or closure on a section")
    impose.add_argument("--section")
    impose.add_argument("--observation", help="observation code to act on")
    impose.add_argument("--cause", choices=weather.CAUSES)
    impose.add_argument("--max-speed", type=int, help="cap km/h")
    impose.add_argument("--closure", action="store_true", help="close the section")
    impose.add_argument("--from", dest="from_date", required=True)
    impose.add_argument("--from-time", default="00:00")
    impose.add_argument("--to", dest="to_date", required=True)
    impose.add_argument("--to-time", default="23:59")
    impose.add_argument("--reason")
    impose.set_defaults(handler=_impose)

    restrictions = sub.add_parser("restrictions", help="list restrictions")
    restrictions.add_argument("--status", choices=weather.RESTRICTION_STATUSES)
    restrictions.add_argument("--section")
    restrictions.add_argument("--on")
    restrictions.set_defaults(handler=_restrictions)

    show = sub.add_parser("show", help="show a restriction and affected trains")
    show.add_argument("ref")
    show.set_defaults(handler=_show)

    for name, handler, help_text in (
        ("lift", _lift, "lift a restriction in force"),
        ("cancel", _cancel, "cancel a restriction not yet started"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("ref")
        parser.add_argument("--date", required=True)
        parser.add_argument("--time", required=True)
        parser.add_argument("--reason", required=True)
        parser.set_defaults(handler=handler)

    sweep = sub.add_parser("sweep", help="expire restrictions whose window ended")
    sweep.add_argument("--date", required=True)
    sweep.add_argument("--time", default="23:59")
    sweep.set_defaults(handler=_sweep)

    check = sub.add_parser("service-check", help="warnings for one service")
    check.add_argument("service")
    check.add_argument("--on")
    check.set_defaults(handler=_service_check)

    report = sub.add_parser("report", help="weather summary over a range")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
