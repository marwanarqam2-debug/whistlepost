"""CLI handlers for the parcels office."""

from __future__ import annotations

import argparse
from typing import Any

from . import parcels
from .errors import ValidationError
from .line import get_station, sections_between
from .store import Store
from .values import parse_date, parse_money_cents


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _weight_g(text: str) -> int:
    try:
        kg = float(text)
    except ValueError as exc:
        raise ValidationError(f"invalid weight in kg: {text!r}") from exc
    grams = round(kg * 1000)
    if grams < 1:
        raise ValidationError("weight must be at least a gram")
    return grams


def _quote(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    origin = get_station(store, args.from_station)
    destination = get_station(store, args.to_station)
    sections = sections_between(store, int(origin["id"]), int(destination["id"]))
    if not sections:
        raise ValidationError(
            f"no line runs from {origin['code']} to {destination['code']}"
        )
    quote = parcels.quote_charge_cents(
        weight_g=_weight_g(args.weight_kg),
        distance_m=sum(int(s["length_m"]) for s in sections),
        kind=args.kind,
        declared_value_cents=parse_money_cents(args.declared_value)
        if args.declared_value
        else 0,
    )
    quote["from_station"] = origin["code"]
    quote["to_station"] = destination["code"]
    return quote


def _accept(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parcels.accept_parcel(
        store,
        args.actor,
        sender_name=args.sender,
        recipient_name=args.recipient,
        from_station=args.from_station,
        to_station=args.to_station,
        description=args.description,
        weight_g=_weight_g(args.weight_kg),
        amount_cents=parse_money_cents(args.amount),
        kind=args.kind,
        declared_value_cents=parse_money_cents(args.declared_value)
        if args.declared_value
        else 0,
        on=_on(args),
    )


def _load(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parcels.load_parcel(
        store,
        args.actor,
        parcel_ref=args.parcel,
        service_ref=args.service,
        on=_on(args),
    )


def _arrive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parcels.arrive_parcel(
        store, args.actor, parcel_ref=args.parcel, on=_on(args)
    )


def _collect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parcels.collect_parcel(
        store,
        args.actor,
        parcel_ref=args.parcel,
        collected_by=args.by,
        amount_cents=parse_money_cents(args.amount) if args.amount else 0,
        on=_on(args),
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    fn = {
        "return": parcels.return_parcel,
        "dispose": parcels.dispose_parcel,
        "lost": parcels.mark_lost,
    }[args.parcel_command]
    return fn(
        store,
        args.actor,
        parcel_ref=args.parcel,
        reason=args.reason,
        on=_on(args),
    )


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parcels.show_parcel(store, args.parcel, on=_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = parcels.list_parcels(
        store, status=args.status, station=args.station, on=_on(args)
    )
    return {"parcels": rows, "count": len(rows)}


def _overdue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = parcels.overdue_parcels(store, on=_on(args))
    return {"overdue": rows, "count": len(rows)}


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return parcels.parcel_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("parcel", help="parcels office and left luggage")
    sub = cmd.add_subparsers(dest="parcel_command", required=True)

    quote = sub.add_parser("quote", help="price a parcel before accepting it")
    quote.add_argument("--from", dest="from_station", required=True)
    quote.add_argument("--to", dest="to_station", required=True)
    quote.add_argument("--weight-kg", required=True)
    quote.add_argument("--kind", default="standard", choices=parcels.KINDS)
    quote.add_argument("--declared-value")
    quote.set_defaults(handler=_quote)

    accept = sub.add_parser("accept", help="accept a parcel over the counter")
    accept.add_argument("--sender", required=True)
    accept.add_argument("--recipient", required=True)
    accept.add_argument("--from", dest="from_station", required=True)
    accept.add_argument("--to", dest="to_station", required=True)
    accept.add_argument("--description", required=True)
    accept.add_argument("--weight-kg", required=True)
    accept.add_argument("--amount", required=True, help="exact carriage charge")
    accept.add_argument("--kind", default="standard", choices=parcels.KINDS)
    accept.add_argument("--declared-value")
    accept.add_argument("--on")
    accept.set_defaults(handler=_accept)

    load = sub.add_parser("load", help="load an accepted parcel onto a service")
    load.add_argument("parcel")
    load.add_argument("--service", required=True)
    load.add_argument("--on", help="service date when the code repeats")
    load.set_defaults(handler=_load)

    arrive = sub.add_parser("arrive", help="parcel onto the destination shelf")
    arrive.add_argument("parcel")
    arrive.add_argument("--on")
    arrive.set_defaults(handler=_arrive)

    collect = sub.add_parser("collect", help="hand an arrived parcel over")
    collect.add_argument("parcel")
    collect.add_argument("--by", required=True, help="who collects it")
    collect.add_argument("--amount", help="exact storage fee due")
    collect.add_argument("--on")
    collect.set_defaults(handler=_collect)

    for name, help_text in (
        ("return", "return a parcel to its sender with a refund"),
        ("dispose", "dispose of a long-unclaimed arrived parcel"),
        ("lost", "mark a parcel lost and pay compensation"),
    ):
        close = sub.add_parser(name, help=help_text)
        close.add_argument("parcel")
        close.add_argument("--reason", required=True)
        close.add_argument("--on")
        close.set_defaults(handler=_close)

    show = sub.add_parser("show", help="a parcel and its custody chain")
    show.add_argument("parcel")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="parcels, optionally on one shelf")
    listing.add_argument("--status", choices=parcels.STATUSES)
    listing.add_argument("--station", help="shelf: accepted here or arrived here")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    overdue = sub.add_parser("overdue", help="arrived parcels past grace days")
    overdue.add_argument("--on")
    overdue.set_defaults(handler=_overdue)

    report = sub.add_parser("report", help="charges, storage, refunds by route")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
