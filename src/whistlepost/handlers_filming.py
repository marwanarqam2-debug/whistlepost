"""CLI handlers for filming and location shoots."""

from __future__ import annotations

import argparse
from typing import Any

from . import filming
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.add_shoot(
        store,
        args.actor,
        title=args.title,
        company=args.company,
        kind=args.kind,
        customer_ref=args.customer,
        enquiry_on=optional_on(args),
    )


def _recce(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.record_recce(
        store,
        args.actor,
        args.shoot,
        station_ref=args.station,
        by_ref=args.by,
        outcome=args.outcome,
        on=optional_on(args),
        note=args.note or "",
    )


def _location(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.add_location(
        store,
        args.actor,
        args.shoot,
        station_ref=args.station,
        on_date=parse_date(args.date),
        start_min=parse_time_minutes(args.start),
        end_min=parse_time_minutes(args.end),
        exclusive=bool(args.exclusive),
        note=args.note or "",
        on=optional_on(args),
    )


def _location_drop(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.drop_location(store, args.actor, args.location, on=optional_on(args))


def _requirement(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.add_requirement(
        store,
        args.actor,
        args.shoot,
        kind=args.kind,
        detail=args.detail or "",
        on=optional_on(args),
    )


def _requirement_decide(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.decide_requirement(
        store, args.actor, args.requirement, status=args.status, on=optional_on(args)
    )


def _compliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.record_compliance(
        store,
        args.actor,
        args.shoot,
        insurance_ref=args.insurance_ref,
        risk_assessment_approved=(
            True if args.risk_approved else (False if args.risk_rejected else None)
        ),
        on=optional_on(args),
    )


def _quote(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.quote(
        store,
        args.actor,
        args.shoot,
        quote_cents=parse_money_cents(args.amount),
        deposit_percent=(
            args.deposit_percent
            if args.deposit_percent is not None
            else filming.DEFAULT_DEPOSIT_PERCENT
        ),
        on=optional_on(args),
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.record_payment(
        store,
        args.actor,
        args.shoot,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount),
        on=optional_on(args),
        note=args.note or "",
    )


def _confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.confirm(store, args.actor, args.shoot, on=optional_on(args))


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.cancel(
        store, args.actor, args.shoot, reason=args.reason or "", on=optional_on(args)
    )


def _start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.start_shooting(store, args.actor, args.shoot, on=optional_on(args))


def _wrap_day(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.wrap_location(
        store,
        args.actor,
        args.location,
        actual_start_min=parse_time_minutes(args.start),
        actual_end_min=parse_time_minutes(args.end),
        note=args.note or "",
        on=optional_on(args),
    )


def _wrap(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.wrap(store, args.actor, args.shoot, on=optional_on(args))


def _invoice(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.invoice(store, args.actor, args.shoot, on=optional_on(args))


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.close(store, args.actor, args.shoot, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = filming.list_shoots(
        store,
        status=args.status,
        kind=args.kind,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"shoots": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.show_shoot(store, args.shoot, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return filming.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("film", help="filming and location shoots")
    sub = cmd.add_subparsers(dest="film_command", required=True)

    add = sub.add_parser("add", help="open a filming enquiry")
    add.add_argument("title")
    add.add_argument("--company", required=True)
    add.add_argument(
        "--kind",
        required=True,
        help="feature, drama, commercial, documentary, stills or music_video",
    )
    add.add_argument("--customer")
    add.add_argument("--on")
    add.set_defaults(handler=_add)

    recce = sub.add_parser("recce", help="record a recce visit")
    recce.add_argument("shoot")
    recce.add_argument("--station", required=True)
    recce.add_argument("--by", required=True)
    recce.add_argument(
        "--outcome", required=True, help="suitable, unsuitable or conditional"
    )
    recce.add_argument("--note")
    recce.add_argument("--on")
    recce.set_defaults(handler=_recce)

    location = sub.add_parser("location", help="book a location day")
    location.add_argument("shoot")
    location.add_argument("--station", required=True)
    location.add_argument("--date", required=True)
    location.add_argument("--start", required=True, help="HH:MM")
    location.add_argument("--end", required=True, help="HH:MM")
    location.add_argument("--exclusive", action="store_true")
    location.add_argument("--note")
    location.add_argument("--on")
    location.set_defaults(handler=_location)

    drop = sub.add_parser("location-drop", help="drop a location day")
    drop.add_argument("location")
    drop.add_argument("--on")
    drop.set_defaults(handler=_location_drop)

    requirement = sub.add_parser("requirement", help="ask for a facility")
    requirement.add_argument("shoot")
    requirement.add_argument(
        "--kind",
        required=True,
        help="locomotive, carriages, station_dressing, catering,"
        " parking or night_shoot",
    )
    requirement.add_argument("--detail")
    requirement.add_argument("--on")
    requirement.set_defaults(handler=_requirement)

    decide = sub.add_parser("requirement-decide", help="agree or decline a facility")
    decide.add_argument("requirement")
    decide.add_argument("status", help="agreed or declined")
    decide.add_argument("--on")
    decide.set_defaults(handler=_requirement_decide)

    compliance = sub.add_parser("compliance", help="insurance and risk paperwork")
    compliance.add_argument("shoot")
    compliance.add_argument("--insurance-ref")
    compliance.add_argument("--risk-approved", action="store_true")
    compliance.add_argument("--risk-rejected", action="store_true")
    compliance.add_argument("--on")
    compliance.set_defaults(handler=_compliance)

    quote = sub.add_parser("quote", help="quote the location fee")
    quote.add_argument("shoot")
    quote.add_argument("--amount", required=True, help="fee, e.g. 12000.00")
    quote.add_argument("--deposit-percent", type=int)
    quote.add_argument("--on")
    quote.set_defaults(handler=_quote)

    pay = sub.add_parser("pay", help="record a deposit, balance or refund")
    pay.add_argument("shoot")
    pay.add_argument("--kind", required=True, help="deposit, balance or refund")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--note")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    for name, help_text, handler in (
        ("confirm", "confirm a ready shoot", _confirm),
        ("start", "cameras roll: confirmed to shooting", _start),
        ("wrap", "wrap the production", _wrap),
        ("invoice", "render the final account", _invoice),
        ("close", "close a settled shoot", _close),
    ):
        step = sub.add_parser(name, help=help_text)
        step.add_argument("shoot")
        step.add_argument("--on")
        step.set_defaults(handler=handler)

    cancel = sub.add_parser("cancel", help="cancel a shoot (tiered fee)")
    cancel.add_argument("shoot")
    cancel.add_argument("--reason")
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    wrap_day = sub.add_parser("wrap-day", help="a location day's wrap report")
    wrap_day.add_argument("location")
    wrap_day.add_argument("--start", required=True, help="actual HH:MM")
    wrap_day.add_argument("--end", required=True, help="actual HH:MM")
    wrap_day.add_argument("--note")
    wrap_day.add_argument("--on")
    wrap_day.set_defaults(handler=_wrap_day)

    listing = sub.add_parser("list", help="list shoots")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one shoot and its file")
    show.add_argument("shoot")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    report = sub.add_parser("report", help="pipeline, fees and station days")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
