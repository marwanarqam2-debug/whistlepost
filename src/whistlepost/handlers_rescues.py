"""CLI handlers for failed-train rescues."""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import Any

from . import rescues
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return rescues.parse_moment(value) if value else None


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.report_rescue(
        store,
        args.actor,
        service_ref=args.service,
        section_ref=args.section,
        chainage_m=args.chainage,
        cause=args.cause,
        passengers_aboard=args.passengers,
        vulnerable_aboard=args.vulnerable or 0,
        description=args.description or "",
        reported_by_ref=args.reported_by,
        at=_at(args),
    )


def _assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.assess(
        store,
        args.actor,
        args.rescue,
        assessed_by_ref=args.by,
        haul_to_station_ref=args.haul_to,
        estimated_clear_minutes=args.estimate,
        notes=args.notes or "",
        at=_at(args),
    )


def _authority(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.issue_authority(
        store,
        args.actor,
        args.rescue,
        issued_by_ref=args.by,
        authority_type=args.type,
        valid_minutes=args.valid_minutes,
        notes=args.notes or "",
        at=_at(args),
    )


def _surrender(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.surrender_authority(store, args.actor, args.rescue, at=_at(args))


def _dispatch(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.dispatch(
        store,
        args.actor,
        args.rescue,
        rescue_loco_ref=args.locomotive,
        driver_ref=args.driver,
        fireman_ref=args.fireman,
        at=_at(args),
    )


def _couple(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.couple(
        store,
        args.actor,
        args.rescue,
        brake_test_passed=not args.brake_test_failed,
        at=_at(args),
    )


def _haul_clear(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.haul_clear(
        store,
        args.actor,
        args.rescue,
        cleared_to_station_ref=args.to,
        at=_at(args),
    )


def _reopen(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.reopen_line(
        store,
        args.actor,
        args.rescue,
        reopened_by_ref=args.by,
        inspection_passed=not args.inspection_failed,
        delay_minutes=args.delay,
        at=_at(args),
    )


def _detrain(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.detrain(
        store,
        args.actor,
        args.rescue,
        count=args.count,
        vulnerable_count=args.vulnerable or 0,
        method=args.method,
        destination_station_ref=args.destination,
        supervised_by_ref=args.supervised_by,
        notes=args.notes or "",
        at=_at(args),
    )


def _welfare(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.welfare_check(
        store,
        args.actor,
        args.rescue,
        checked_by_ref=args.by,
        passengers_present=args.present,
        water_provided=args.water,
        food_provided=args.food,
        medical_needed=args.medical,
        notes=args.notes or "",
        at=_at(args),
    )


def _transport(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.book_transport(
        store,
        args.actor,
        args.rescue,
        kind=args.kind,
        provider=args.provider,
        capacity=args.capacity,
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        departs_at=rescues.parse_moment(args.departs) if args.departs else None,
        reference=args.reference or "",
        at=_at(args),
    )


def _transport_update(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.update_transport(
        store,
        args.actor,
        args.transport,
        status=args.status,
        passengers_carried=args.carried,
        at=_at(args),
    )


def _log(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.log_entry(
        store,
        args.actor,
        args.rescue,
        kind=args.kind,
        summary=args.summary,
        delay_minutes=args.delay or 0,
        recorded_by_ref=args.by,
        at=_at(args),
    )


def _cancel_service(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.record_cancellation(
        store,
        args.actor,
        args.rescue,
        service_ref=args.service,
        service_on=parse_date(args.on) if args.on else None,
        passengers_affected=args.affected or 0,
        refund_liability_cents=(
            parse_money_cents(args.refund) if args.refund else None
        ),
        at=_at(args),
    )


def _cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.record_cost(
        store,
        args.actor,
        args.rescue,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount),
        coal_kg=args.coal_kg,
        crew_minutes=args.crew_minutes,
        vouchers_issued=args.vouchers,
        incurred_on=parse_date(args.date) if args.date else None,
        reference=args.reference or "",
        notes=args.notes or "",
        at=_at(args),
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.close(store, args.actor, args.rescue, at=_at(args))


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.cancel_rescue(
        store, args.actor, args.rescue, reason=args.reason, at=_at(args)
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = rescues.list_rescues(
        store,
        status=args.status,
        cause=args.cause,
        section_ref=args.section,
        on=optional_on(args),
        now=_at(args),
    )
    return {"rescues": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.show_rescue(store, args.rescue, now=_at(args))


def _compliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.compliance(store, args.rescue, now=_at(args))


def _settlement(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.settlement_summary(store, args.rescue, now=_at(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.due_list(store, now=_at(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return rescues.report(store, now=_at(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("rescue", help="failed-train rescue operations")
    sub = cmd.add_subparsers(dest="rescue_command", required=True)

    add = sub.add_parser("add", help="report a failed train in a section")
    add.add_argument("service", help="failed service code")
    add.add_argument("section", help="section it failed in")
    add.add_argument("--chainage", type=int, required=True, help="metres in")
    add.add_argument("--cause", choices=rescues.CAUSES, required=True)
    add.add_argument("--passengers", type=int, required=True)
    add.add_argument("--vulnerable", type=int, help="of those aboard")
    add.add_argument("--description")
    add.add_argument("--reported-by", help="person code")
    add.add_argument("--at", help="YYYY-MM-DDTHH:MM")
    add.set_defaults(handler=_add)

    assess = sub.add_parser("assess", help="assess the failure")
    assess.add_argument("rescue")
    assess.add_argument("--by", required=True, help="station master or guard")
    assess.add_argument("--haul-to", help="station to clear to")
    assess.add_argument("--estimate", type=int, help="minutes to clear")
    assess.add_argument("--notes")
    assess.add_argument("--at")
    assess.set_defaults(handler=_assess)

    authority = sub.add_parser("authority", help="issue/renew section authority")
    authority.add_argument("rescue")
    authority.add_argument("--by", required=True, help="signalman")
    authority.add_argument("--type", choices=rescues.AUTHORITY_TYPES, default="token")
    authority.add_argument("--valid-minutes", type=int, default=120)
    authority.add_argument("--notes")
    authority.add_argument("--at")
    authority.set_defaults(handler=_authority)

    surrender = sub.add_parser("surrender", help="surrender the authority")
    surrender.add_argument("rescue")
    surrender.add_argument("--at")
    surrender.set_defaults(handler=_surrender)

    dispatch = sub.add_parser("dispatch", help="dispatch the rescue engine")
    dispatch.add_argument("rescue")
    dispatch.add_argument("--locomotive", required=True)
    dispatch.add_argument("--driver", required=True)
    dispatch.add_argument("--fireman", help="required for steam")
    dispatch.add_argument("--at")
    dispatch.set_defaults(handler=_dispatch)

    couple = sub.add_parser("couple", help="couple to the dead train")
    couple.add_argument("rescue")
    couple.add_argument("--brake-test-failed", action="store_true")
    couple.add_argument("--at")
    couple.set_defaults(handler=_couple)

    haul = sub.add_parser("haul-clear", help="haul the dead train clear")
    haul.add_argument("rescue")
    haul.add_argument("--to", required=True, help="station cleared to")
    haul.add_argument("--at")
    haul.set_defaults(handler=_haul_clear)

    reopen = sub.add_parser("reopen", help="reopen the line")
    reopen.add_argument("rescue")
    reopen.add_argument("--by", required=True, help="signalman")
    reopen.add_argument("--inspection-failed", action="store_true")
    reopen.add_argument("--delay", type=int, help="delay minutes attributed")
    reopen.add_argument("--at")
    reopen.set_defaults(handler=_reopen)

    detrain = sub.add_parser("detrain", help="detrain passengers")
    detrain.add_argument("rescue")
    detrain.add_argument("--count", type=int, required=True)
    detrain.add_argument("--vulnerable", type=int)
    detrain.add_argument(
        "--method", choices=rescues.DETRAIN_METHODS, default="lineside"
    )
    detrain.add_argument("--destination", help="station, platform method")
    detrain.add_argument("--supervised-by", help="guard or station master")
    detrain.add_argument("--notes")
    detrain.add_argument("--at")
    detrain.set_defaults(handler=_detrain)

    welfare = sub.add_parser("welfare", help="welfare check on those aboard")
    welfare.add_argument("rescue")
    welfare.add_argument("--by", required=True)
    welfare.add_argument("--present", type=int, help="headcount aboard")
    welfare.add_argument("--water", action="store_true")
    welfare.add_argument("--food", action="store_true")
    welfare.add_argument("--medical", action="store_true")
    welfare.add_argument("--notes")
    welfare.add_argument("--at")
    welfare.set_defaults(handler=_welfare)

    transport = sub.add_parser("transport", help="book onward transport")
    transport.add_argument("rescue")
    transport.add_argument("--kind", choices=rescues.TRANSPORT_KINDS, required=True)
    transport.add_argument("--provider", required=True)
    transport.add_argument("--capacity", type=int, required=True)
    transport.add_argument("--cost")
    transport.add_argument("--departs", help="YYYY-MM-DDTHH:MM")
    transport.add_argument("--reference")
    transport.add_argument("--at")
    transport.set_defaults(handler=_transport)

    update = sub.add_parser("transport-update", help="move transport on")
    update.add_argument("transport")
    update.add_argument(
        "--status", choices=tuple(rescues.TRANSPORT_STATUSES), required=True
    )
    update.add_argument("--carried", type=int, help="on departure")
    update.add_argument("--at")
    update.set_defaults(handler=_transport_update)

    log = sub.add_parser("log", help="add a timeline entry")
    log.add_argument("rescue")
    log.add_argument("--kind", choices=rescues.LOGGABLE_KINDS, default="note")
    log.add_argument("--summary", required=True)
    log.add_argument("--delay", type=int, help="delay minutes attributed")
    log.add_argument("--by")
    log.add_argument("--at")
    log.set_defaults(handler=_log)

    cancel_service = sub.add_parser(
        "cancel-service", help="record a knock-on cancellation"
    )
    cancel_service.add_argument("rescue")
    cancel_service.add_argument("service")
    cancel_service.add_argument("--on", help="service date")
    cancel_service.add_argument("--affected", type=int)
    cancel_service.add_argument("--refund", help="refund liability")
    cancel_service.add_argument("--at")
    cancel_service.set_defaults(handler=_cancel_service)

    cost = sub.add_parser("cost", help="record a settlement cost")
    cost.add_argument("rescue")
    cost.add_argument("--kind", choices=rescues.COST_KINDS, required=True)
    cost.add_argument("--amount", required=True)
    cost.add_argument("--coal-kg", type=int)
    cost.add_argument("--crew-minutes", type=int)
    cost.add_argument("--vouchers", type=int)
    cost.add_argument("--date", help="incurred date")
    cost.add_argument("--reference")
    cost.add_argument("--notes")
    cost.add_argument("--at")
    cost.set_defaults(handler=_cost)

    close = sub.add_parser("close", help="close a reopened rescue")
    close.add_argument("rescue")
    close.add_argument("--at")
    close.set_defaults(handler=_close)

    cancel = sub.add_parser("cancel", help="stand down before dispatch")
    cancel.add_argument("rescue")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--at")
    cancel.set_defaults(handler=_cancel)

    listing = sub.add_parser("list", help="list rescues")
    listing.add_argument("--status", choices=tuple(rescues.RESCUE_STATUSES))
    listing.add_argument("--cause", choices=rescues.CAUSES)
    listing.add_argument("--section")
    listing.add_argument("--on", help="reported date")
    listing.add_argument("--at", help="as-of moment")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one rescue in full")
    show.add_argument("rescue")
    show.add_argument("--at", help="as-of moment")
    show.set_defaults(handler=_show)

    compliance = sub.add_parser("compliance", help="compliance check")
    compliance.add_argument("rescue")
    compliance.add_argument("--at", help="as-of moment")
    compliance.set_defaults(handler=_compliance)

    settlement = sub.add_parser("settlement", help="settlement summary")
    settlement.add_argument("rescue")
    settlement.add_argument("--at", help="as-of moment")
    settlement.set_defaults(handler=_settlement)

    due = sub.add_parser("due", help="welfare, authority and transport due")
    due.add_argument("--at", help="as-of moment")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="rescue totals")
    report.add_argument("--at", help="as-of moment")
    report.set_defaults(handler=_report)
