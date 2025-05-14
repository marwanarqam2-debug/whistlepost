"""CLI handlers for visiting locomotives."""

from __future__ import annotations

import argparse
from typing import Any

from . import visitors
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_tonnes_kg


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.add_visit(
        store,
        args.actor,
        owner_name=args.owner,
        loco_number=args.number,
        kind=args.kind,
        weight_kg=parse_tonnes_kg(args.weight),
        axle_count=args.axles,
        length_m=args.length,
        max_speed_kmh=args.max_speed,
        exam_due=parse_date(args.exam_due),
        arrival_on=parse_date(args.arrival),
        departure_on=parse_date(args.departure),
        transport_mode=args.transport,
        daily_hire_fee_cents=parse_money_cents(args.daily_fee),
        planned_running_days=args.planned_days,
        owner_contact=args.contact or "",
        home_railway=args.home_railway or "",
        loco_name=args.name,
        loco_class=args.loco_class or "",
        wheel_arrangement=args.wheel or "",
        boiler_cert_expires=(
            parse_date(args.boiler_expires) if args.boiler_expires else None
        ),
        min_running_days=args.min_days or 0,
        deposit_cents=(parse_money_cents(args.deposit) if args.deposit else None),
        coal_rate_cents_per_kg=(
            parse_money_cents(args.coal_rate)
            if args.coal_rate
            else visitors.DEFAULT_COAL_RATE_CENTS_PER_KG
        ),
        water_rate_cents_per_kl=(
            parse_money_cents(args.water_rate)
            if args.water_rate
            else visitors.DEFAULT_WATER_RATE_CENTS_PER_KL
        ),
        on=optional_on(args),
    )


def _insurance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.record_insurance(
        store,
        args.actor,
        args.visit,
        insurer=args.insurer,
        policy_ref=args.policy,
        cover_value_cents=parse_money_cents(args.cover),
        starts_on=parse_date(args.starts),
        expires_on=parse_date(args.expires),
        on=optional_on(args),
    )


def _movement(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.book_movement(
        store,
        args.actor,
        args.visit,
        direction=args.direction,
        mode=args.mode,
        movement_on=parse_date(args.date),
        carrier=args.carrier or "",
        reference=args.reference or "",
        capacity_kg=parse_tonnes_kg(args.capacity) if args.capacity else None,
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        on=optional_on(args),
    )


def _cancel_movement(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.cancel_movement(
        store,
        args.actor,
        args.visit,
        direction=args.direction,
        on=optional_on(args),
    )


def _arrive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.arrive(store, args.actor, args.visit, on=optional_on(args))


def _assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.assess_section(
        store,
        args.actor,
        args.visit,
        section_ref=args.section,
        section_axle_limit_kg=parse_tonnes_kg(args.axle_limit),
        gauging=args.gauging,
        assessed_by_ref=args.by,
        speed_cap_kmh=args.speed_cap,
        notes=args.notes or "",
        assessed_on=parse_date(args.date) if args.date else None,
        on=optional_on(args),
    )


def _gauging(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.record_gauging(
        store,
        args.actor,
        args.visit,
        result=args.result,
        checked_by_ref=args.by,
        gauged_on=parse_date(args.date) if args.date else None,
        on=optional_on(args),
    )


def _pilot(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.assign_pilot(
        store,
        args.actor,
        args.visit,
        pilot_ref=args.pilot,
        role=args.role,
        on=optional_on(args),
    )


def _run_day(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.record_running_day(
        store,
        args.actor,
        args.visit,
        run_on=parse_date(args.date),
        coal_kg=args.coal_kg or 0,
        water_litres=args.water_litres or 0,
        pilot_ref=args.pilot,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _damage(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.report_damage(
        store,
        args.actor,
        args.visit,
        occurred_on=parse_date(args.date),
        description=args.description,
        liability=args.liability,
        estimated_cost_cents=parse_money_cents(args.estimate),
        railway_share_percent=args.share,
        owner_notified_on=parse_date(args.notified) if args.notified else None,
        on=optional_on(args),
    )


def _notify_damage(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.notify_damage(
        store,
        args.actor,
        args.damage,
        notified_on=parse_date(args.date) if args.date else None,
        on=optional_on(args),
    )


def _resolve_damage(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.resolve_damage(
        store,
        args.actor,
        args.damage,
        actual_cost_cents=parse_money_cents(args.actual),
        resolved_on=parse_date(args.date) if args.date else None,
        on=optional_on(args),
    )


def _extend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.extend(
        store,
        args.actor,
        args.visit,
        new_departure_on=parse_date(args.departure),
        on=optional_on(args),
    )


def _depart(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.depart(store, args.actor, args.visit, on=optional_on(args))


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.cancel(
        store, args.actor, args.visit, reason=args.reason, on=optional_on(args)
    )


def _pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.record_payment(
        store,
        args.actor,
        args.visit,
        amount_cents=parse_money_cents(args.amount),
        method=args.method,
        on=optional_on(args),
    )


def _settle(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.settle(store, args.actor, args.visit, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = visitors.list_visits(
        store,
        status=args.status,
        kind=args.kind,
        owner=args.owner,
        on=optional_on(args),
    )
    return {"visits": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.show_visit(store, args.visit, on=optional_on(args))


def _invoice(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.invoice_summary(store, args.visit, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return visitors.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("visitor", help="visiting locomotives for galas")
    sub = cmd.add_subparsers(dest="visitor_command", required=True)

    add = sub.add_parser("add", help="agree a visiting locomotive")
    add.add_argument("--owner", required=True)
    add.add_argument("--contact")
    add.add_argument("--home-railway")
    add.add_argument("--number", required=True, help="locomotive number")
    add.add_argument("--name", help="locomotive name")
    add.add_argument("--class", dest="loco_class")
    add.add_argument("--kind", choices=visitors.KINDS, required=True)
    add.add_argument("--wheel", help="wheel arrangement, e.g. 2-6-2")
    add.add_argument("--weight", required=True, help="tonnes, e.g. 64.5")
    add.add_argument("--axles", type=int, required=True)
    add.add_argument("--length", type=int, required=True, help="metres")
    add.add_argument("--max-speed", type=int, required=True, help="km/h")
    add.add_argument("--boiler-expires", help="steam only, YYYY-MM-DD")
    add.add_argument("--exam-due", required=True)
    add.add_argument("--arrival", required=True)
    add.add_argument("--departure", required=True)
    add.add_argument("--transport", choices=visitors.TRANSPORT_MODES, required=True)
    add.add_argument("--daily-fee", required=True, help="per running day")
    add.add_argument("--planned-days", type=int, required=True)
    add.add_argument("--min-days", type=int, help="minimum running days")
    add.add_argument("--deposit", help="default a quarter of planned hire")
    add.add_argument("--coal-rate", help="per kg, e.g. 0.50")
    add.add_argument("--water-rate", help="per kilolitre, e.g. 3.00")
    add.add_argument("--on", help="agreement date")
    add.set_defaults(handler=_add)

    insurance = sub.add_parser("insurance", help="record cover spanning the visit")
    insurance.add_argument("visit")
    insurance.add_argument("--insurer", required=True)
    insurance.add_argument("--policy", required=True)
    insurance.add_argument("--cover", required=True, help="cover value")
    insurance.add_argument("--starts", required=True)
    insurance.add_argument("--expires", required=True)
    insurance.add_argument("--on")
    insurance.set_defaults(handler=_insurance)

    movement = sub.add_parser("movement", help="book transport in or out")
    movement.add_argument("visit")
    movement.add_argument("--direction", choices=visitors.DIRECTIONS, required=True)
    movement.add_argument("--mode", choices=visitors.TRANSPORT_MODES, required=True)
    movement.add_argument("--date", required=True)
    movement.add_argument("--carrier", help="low-loader carrier")
    movement.add_argument("--capacity", help="loader capacity, tonnes")
    movement.add_argument("--reference", help="rail-freight consignment")
    movement.add_argument("--cost", help="movement cost")
    movement.add_argument("--on")
    movement.set_defaults(handler=_movement)

    cancel_movement = sub.add_parser("cancel-movement", help="cancel transport")
    cancel_movement.add_argument("visit")
    cancel_movement.add_argument(
        "--direction", choices=visitors.DIRECTIONS, required=True
    )
    cancel_movement.add_argument("--on")
    cancel_movement.set_defaults(handler=_cancel_movement)

    arrive = sub.add_parser("arrive", help="the engine arrives on site")
    arrive.add_argument("visit")
    arrive.add_argument("--on")
    arrive.set_defaults(handler=_arrive)

    assess = sub.add_parser("assess", help="assess route availability")
    assess.add_argument("visit")
    assess.add_argument("section")
    assess.add_argument("--axle-limit", required=True, help="tonnes per axle")
    assess.add_argument("--gauging", choices=visitors.CLEARANCE_GAUGING, required=True)
    assess.add_argument("--speed-cap", type=int, help="km/h, restricted only")
    assess.add_argument("--by", required=True, help="assessing engineer")
    assess.add_argument("--date", help="assessment date")
    assess.add_argument("--notes")
    assess.add_argument("--on")
    assess.set_defaults(handler=_assess)

    gauging = sub.add_parser("gauging", help="record the gauging check")
    gauging.add_argument("visit")
    gauging.add_argument("--result", choices=visitors.GAUGING_RESULTS, required=True)
    gauging.add_argument("--by", required=True, help="checking fitter")
    gauging.add_argument("--date")
    gauging.add_argument("--on")
    gauging.set_defaults(handler=_gauging)

    pilot = sub.add_parser("pilot", help="assign the home pilot")
    pilot.add_argument("visit")
    pilot.add_argument("--pilot", required=True)
    pilot.add_argument("--role", choices=visitors.PILOT_ROLES, required=True)
    pilot.add_argument("--on")
    pilot.set_defaults(handler=_pilot)

    run_day = sub.add_parser("run-day", help="record a running day")
    run_day.add_argument("visit")
    run_day.add_argument("--date", required=True)
    run_day.add_argument("--coal-kg", type=int)
    run_day.add_argument("--water-litres", type=int)
    run_day.add_argument("--pilot", help="pilot riding that day")
    run_day.add_argument("--notes")
    run_day.add_argument("--on")
    run_day.set_defaults(handler=_run_day)

    damage = sub.add_parser("damage", help="report damage during the visit")
    damage.add_argument("visit")
    damage.add_argument("--date", required=True)
    damage.add_argument("--description", required=True)
    damage.add_argument("--liability", choices=visitors.LIABILITIES, required=True)
    damage.add_argument("--share", type=int, help="railway share %, shared only")
    damage.add_argument("--estimate", required=True)
    damage.add_argument("--notified", help="owner notified date")
    damage.add_argument("--on")
    damage.set_defaults(handler=_damage)

    notify = sub.add_parser("notify-damage", help="owner notified of damage")
    notify.add_argument("damage")
    notify.add_argument("--date")
    notify.add_argument("--on")
    notify.set_defaults(handler=_notify_damage)

    resolve = sub.add_parser("resolve-damage", help="resolve damage at cost")
    resolve.add_argument("damage")
    resolve.add_argument("--actual", required=True)
    resolve.add_argument("--date")
    resolve.add_argument("--on")
    resolve.set_defaults(handler=_resolve_damage)

    extend = sub.add_parser("extend", help="extend the visit")
    extend.add_argument("visit")
    extend.add_argument("--departure", required=True, help="new departure date")
    extend.add_argument("--on")
    extend.set_defaults(handler=_extend)

    depart = sub.add_parser("depart", help="the engine goes home")
    depart.add_argument("visit")
    depart.add_argument("--on")
    depart.set_defaults(handler=_depart)

    cancel = sub.add_parser("cancel", help="cancel before arrival, fee by notice")
    cancel.add_argument("visit")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    pay = sub.add_parser("pay", help="pay a deposit or balance instalment")
    pay.add_argument("visit")
    pay.add_argument("--amount", required=True)
    pay.add_argument("--method", choices=visitors.PAYMENT_METHODS, default="transfer")
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay)

    settle = sub.add_parser("settle", help="settle a departed visit")
    settle.add_argument("visit")
    settle.add_argument("--on")
    settle.set_defaults(handler=_settle)

    listing = sub.add_parser("list", help="list visiting locomotives")
    listing.add_argument("--status", choices=visitors.VISIT_STATUSES)
    listing.add_argument("--kind", choices=visitors.KINDS)
    listing.add_argument("--owner")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one visit in full")
    show.add_argument("visit")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    invoice = sub.add_parser("invoice", help="invoicing summary for a visit")
    invoice.add_argument("visit")
    invoice.add_argument("--on")
    invoice.set_defaults(handler=_invoice)

    due = sub.add_parser("due", help="deposits, cover and gauging due")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="visiting locomotive totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
