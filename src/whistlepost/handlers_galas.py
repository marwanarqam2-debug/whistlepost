"""CLI handlers for gala weekends."""

from __future__ import annotations

import argparse
from typing import Any

from . import galas
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_time_minutes, parse_tonnes_kg


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.create_gala(
        store,
        args.actor,
        name=args.name,
        starts_on=parse_date(args.starts),
        ends_on=parse_date(args.ends),
        theme=args.theme or "",
        on=optional_on(args),
    )


def _roster_loco(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.roster_locomotive(
        store,
        args.actor,
        args.gala,
        loco_ref=args.loco,
        visitor_ref=args.visitor,
        steaming_from=parse_date(args.steaming_from) if args.steaming_from else None,
        steaming_to=parse_date(args.steaming_to) if args.steaming_to else None,
        hire_fee_cents=parse_money_cents(args.hire_fee) if args.hire_fee else None,
        on=optional_on(args),
    )


def _withdraw_loco(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.withdraw_locomotive(
        store,
        args.actor,
        args.gala,
        args.roster_id,
        reason=args.reason,
        on=optional_on(args),
    )


def _pay_fee(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.pay_hire_fee(
        store,
        args.actor,
        args.gala,
        args.roster_id,
        amount_cents=parse_money_cents(args.amount),
        on=optional_on(args),
    )


def _waive_fee(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.waive_hire_fee(
        store,
        args.actor,
        args.gala,
        args.roster_id,
        reason=args.reason,
        on=optional_on(args),
    )


def _slot(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.plan_slot(
        store,
        args.actor,
        args.gala,
        roster_id=args.roster_id,
        section_ref=args.section,
        slot_on=parse_date(args.date),
        depart_min=parse_time_minutes(args.departs),
        arrive_min=parse_time_minutes(args.arrives),
        direction=args.direction,
        origin_ref=args.origin,
        platform=args.platform,
        trailing_kg=parse_tonnes_kg(args.trailing) if args.trailing else 0,
        on=optional_on(args),
    )


def _cancel_slot(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.cancel_slot(store, args.actor, args.slot, on=optional_on(args))


def _product(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.add_product(
        store,
        args.actor,
        args.gala,
        name=args.name,
        kind=args.kind,
        price_cents=parse_money_cents(args.price),
        capacity_per_day=args.capacity,
        validity_days=args.validity_days,
        concession_price_cents=(
            parse_money_cents(args.concession_price) if args.concession_price else None
        ),
        admissions_per_ticket=args.admissions,
        on=optional_on(args),
    )


def _withdraw_product(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.withdraw_product(store, args.actor, args.product, on=optional_on(args))


def _sell(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.sell_tickets(
        store,
        args.actor,
        args.product,
        buyer_name=args.buyer,
        quantity=args.quantity or 1,
        concession=bool(args.concession),
        valid_from=parse_date(args.valid_from) if args.valid_from else None,
        on=optional_on(args),
    )


def _refund(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.refund_sale(store, args.actor, args.sale, on=optional_on(args))


def _check_in(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.check_in(store, args.actor, args.sale, on=optional_on(args))


def _shift(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.roster_shift(
        store,
        args.actor,
        args.gala,
        person_ref=args.person,
        role=args.role,
        shift_on=parse_date(args.date),
        start_min=parse_time_minutes(args.starts),
        end_min=parse_time_minutes(args.ends),
        station_ref=args.station,
        on=optional_on(args),
    )


def _cancel_shift(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.cancel_shift(
        store, args.actor, args.gala, args.shift_id, on=optional_on(args)
    )


def _publish(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.publish(store, args.actor, args.gala, on=optional_on(args))


def _start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.start(store, args.actor, args.gala, on=optional_on(args))


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.close(store, args.actor, args.gala, on=optional_on(args))


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.cancel(
        store, args.actor, args.gala, reason=args.reason, on=optional_on(args)
    )


def _readiness(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.readiness(store, args.gala, on=optional_on(args))


def _settlement(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.settlement(store, args.gala, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = galas.list_galas(
        store, status=args.status, theme=args.theme, on=optional_on(args)
    )
    return {"galas": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.show_gala(store, args.gala, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return galas.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("gala", help="gala weekends")
    sub = cmd.add_subparsers(dest="gala_command", required=True)

    add = sub.add_parser("add", help="create a gala weekend")
    add.add_argument("--name", required=True)
    add.add_argument("--theme")
    add.add_argument("--starts", required=True, help="YYYY-MM-DD")
    add.add_argument("--ends", required=True, help="YYYY-MM-DD")
    add.add_argument("--on", help="creation date")
    add.set_defaults(handler=_add)

    roster = sub.add_parser("roster-loco", help="roster an engine to the gala")
    roster.add_argument("gala")
    roster.add_argument("--loco", help="home locomotive number")
    roster.add_argument("--visitor", help="visiting locomotive code")
    roster.add_argument("--steaming-from")
    roster.add_argument("--steaming-to")
    roster.add_argument("--hire-fee", help="default: visitor daily fee x days")
    roster.add_argument("--on")
    roster.set_defaults(handler=_roster_loco)

    withdraw = sub.add_parser("withdraw-loco", help="withdraw a rostered engine")
    withdraw.add_argument("gala")
    withdraw.add_argument("roster_id", type=int)
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--on")
    withdraw.set_defaults(handler=_withdraw_loco)

    pay = sub.add_parser("pay-fee", help="pay a hire-fee instalment")
    pay.add_argument("gala")
    pay.add_argument("roster_id", type=int)
    pay.add_argument("--amount", required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_pay_fee)

    waive = sub.add_parser("waive-fee", help="waive a hire-fee balance")
    waive.add_argument("gala")
    waive.add_argument("roster_id", type=int)
    waive.add_argument("--reason", required=True)
    waive.add_argument("--on")
    waive.set_defaults(handler=_waive_fee)

    slot = sub.add_parser("slot", help="plan a gala service over a section")
    slot.add_argument("gala")
    slot.add_argument("--roster-id", type=int, required=True)
    slot.add_argument("--section", required=True)
    slot.add_argument("--date", required=True)
    slot.add_argument("--departs", required=True, help="HH:MM")
    slot.add_argument("--arrives", required=True, help="HH:MM")
    slot.add_argument("--direction", choices=galas.DIRECTIONS, required=True)
    slot.add_argument("--origin", help="origin station code")
    slot.add_argument("--platform", type=int)
    slot.add_argument("--trailing", help="trailing load, tonnes")
    slot.add_argument("--on")
    slot.set_defaults(handler=_slot)

    cancel_slot = sub.add_parser("cancel-slot", help="cancel a planned slot")
    cancel_slot.add_argument("slot")
    cancel_slot.add_argument("--on")
    cancel_slot.set_defaults(handler=_cancel_slot)

    product = sub.add_parser("product", help="put a rover product on sale")
    product.add_argument("gala")
    product.add_argument("--name", required=True)
    product.add_argument("--kind", choices=galas.PRODUCT_KINDS, required=True)
    product.add_argument("--price", required=True)
    product.add_argument("--concession-price")
    product.add_argument("--capacity", type=int, required=True, help="per day")
    product.add_argument("--validity-days", type=int)
    product.add_argument("--admissions", type=int, help="family tickets")
    product.add_argument("--on")
    product.set_defaults(handler=_product)

    withdraw_product = sub.add_parser("withdraw-product", help="stop selling")
    withdraw_product.add_argument("product")
    withdraw_product.add_argument("--on")
    withdraw_product.set_defaults(handler=_withdraw_product)

    sell = sub.add_parser("sell", help="sell rover tickets")
    sell.add_argument("product")
    sell.add_argument("--buyer", required=True)
    sell.add_argument("--quantity", type=int)
    sell.add_argument("--concession", action="store_true")
    sell.add_argument("--valid-from")
    sell.add_argument("--on")
    sell.set_defaults(handler=_sell)

    refund = sub.add_parser("refund", help="refund a sale by notice tier")
    refund.add_argument("sale")
    refund.add_argument("--on")
    refund.set_defaults(handler=_refund)

    check_in = sub.add_parser("check-in", help="admit a buyer, issue wristband")
    check_in.add_argument("sale")
    check_in.add_argument("--on")
    check_in.set_defaults(handler=_check_in)

    shift = sub.add_parser("shift", help="roster a gala shift")
    shift.add_argument("gala")
    shift.add_argument("--person", required=True)
    shift.add_argument("--role", choices=galas.GALA_ROLES, required=True)
    shift.add_argument("--date", required=True)
    shift.add_argument("--starts", required=True, help="HH:MM")
    shift.add_argument("--ends", required=True, help="HH:MM")
    shift.add_argument("--station")
    shift.add_argument("--on")
    shift.set_defaults(handler=_shift)

    cancel_shift = sub.add_parser("cancel-shift", help="cancel a rostered shift")
    cancel_shift.add_argument("gala")
    cancel_shift.add_argument("shift_id", type=int)
    cancel_shift.add_argument("--on")
    cancel_shift.set_defaults(handler=_cancel_shift)

    publish = sub.add_parser("publish", help="publish the gala")
    publish.add_argument("gala")
    publish.add_argument("--on")
    publish.set_defaults(handler=_publish)

    start = sub.add_parser("start", help="start the gala weekend")
    start.add_argument("gala")
    start.add_argument("--on")
    start.set_defaults(handler=_start)

    close = sub.add_parser("close", help="close a settled gala")
    close.add_argument("gala")
    close.add_argument("--on")
    close.set_defaults(handler=_close)

    cancel = sub.add_parser("cancel", help="cancel, refunding buyers in full")
    cancel.add_argument("gala")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_cancel)

    readiness = sub.add_parser("readiness", help="blockers before the start")
    readiness.add_argument("gala")
    readiness.add_argument("--on")
    readiness.set_defaults(handler=_readiness)

    settlement = sub.add_parser("settlement", help="revenue against hire fees")
    settlement.add_argument("gala")
    settlement.add_argument("--on")
    settlement.set_defaults(handler=_settlement)

    listing = sub.add_parser("list", help="list galas")
    listing.add_argument("--status", choices=tuple(galas.GALA_STATUSES))
    listing.add_argument("--theme")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one gala in full")
    show.add_argument("gala")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    due = sub.add_parser("due", help="galas needing attention")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="gala totals")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
