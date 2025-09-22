"""CLI handlers for ballast and sleeper renewal."""

from __future__ import annotations

import argparse
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from . import ballast
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents, parse_tonnes_kg


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return ballast.parse_moment(value) if value else None


def _tonnes_or_zero(text: str | None) -> int:
    """Tonnes to kilograms where zero is a real answer (a count)."""
    if text is None:
        return 0
    try:
        tonnes = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid weight: {text!r}") from exc
    if not tonnes.is_finite() or tonnes < 0:
        raise ValidationError(f"weight must not be negative: {text!r}")
    kg = tonnes * 1000
    if kg != kg.to_integral_value():
        raise ValidationError(f"weight is finer than 1kg: {text!r}")
    return int(kg)


def _readings(args: argparse.Namespace) -> list[tuple[int, int, int, int]]:
    """Parse repeated --reading OFFSET:DEPTH:CROSS:SHOULDER."""
    readings: list[tuple[int, int, int, int]] = []
    for item in args.reading or []:
        parts = item.split(":")
        if len(parts) != 4:
            raise ValidationError(
                f"reading must look like OFFSET:DEPTH:CROSS:SHOULDER: {item!r}"
            )
        try:
            offset, depth, cross, shoulder = (int(p) for p in parts)
        except ValueError as exc:
            raise ValidationError(
                f"reading must look like OFFSET:DEPTH:CROSS:SHOULDER: {item!r}"
            ) from exc
        readings.append((offset, depth, cross, shoulder))
    return readings


def _source_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.add_source(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        supplier=args.supplier,
        location=args.location,
        material=args.material,
        gradation_min_mm=args.gradation_min,
        gradation_max_mm=args.gradation_max,
        max_fines_permille=(args.max_fines if args.max_fines is not None else 50),
        price_per_tonne_cents=(
            parse_money_cents(args.price_per_tonne) if args.price_per_tonne else 0
        ),
        haul_distance_m=args.haul_m or 0,
        notes=args.notes or "",
        at=_at(args),
    )


def _source_approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.approve_source(
        store,
        args.actor,
        args.source,
        approved_by_ref=args.by,
        approved_on=parse_date(args.approved),
        approval_expires_on=parse_date(args.expires),
        at=_at(args),
    )


def _source_suspend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.suspend_source(
        store,
        args.actor,
        args.source,
        suspended_by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _source_price(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.set_source_price(
        store,
        args.actor,
        args.source,
        price_per_tonne_cents=parse_money_cents(args.price_per_tonne),
        by_ref=args.by,
        at=_at(args),
    )


def _source_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_sources(store, status=args.status, on=optional_on(args))
    return {"ballast_sources": rows, "count": len(rows)}


def _source_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.show_source(store, args.source, on=optional_on(args))


def _pile_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.add_stockpile(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        station_ref=args.station,
        location=args.location,
        material=args.material,
        keeper_ref=args.keeper,
        capacity_kg=parse_tonnes_kg(args.capacity_tonnes),
        min_stock_kg=_tonnes_or_zero(args.min_stock_tonnes),
        notes=args.notes or "",
        at=_at(args),
    )


def _pile_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_stockpiles(store, status=args.status, at=_at(args))
    return {"ballast_stockpiles": rows, "count": len(rows)}


def _pile_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.show_stockpile(store, args.stockpile, at=_at(args))


def _pile_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.set_stockpile_status(
        store,
        args.actor,
        args.stockpile,
        args.status,
        reason=args.reason or "",
        at=_at(args),
    )


def _pile_limits(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.set_stockpile_limits(
        store,
        args.actor,
        args.stockpile,
        min_stock_kg=_tonnes_or_zero(args.min_stock_tonnes),
        by_ref=args.by,
        capacity_kg=(
            parse_tonnes_kg(args.capacity_tonnes) if args.capacity_tonnes else None
        ),
        at=_at(args),
    )


def _delivery_book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.book_delivery(
        store,
        args.actor,
        source_ref=args.source,
        stockpile_ref=args.stockpile,
        weighbridge_ticket=args.ticket,
        vehicle_reg=args.vehicle,
        gross_kg=args.gross_kg,
        tare_kg=args.tare_kg,
        received_by_ref=args.by,
        contamination_permille=args.contamination or 0,
        delivered_at=(ballast.parse_moment(args.delivered) if args.delivered else None),
        notes=args.notes or "",
        at=_at(args),
    )


def _delivery_decide(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.decide_delivery(
        store,
        args.actor,
        args.delivery,
        args.decision,
        decided_by_ref=args.by,
        reason=args.reason or "",
        at=_at(args),
    )


def _delivery_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_deliveries(
        store,
        stockpile_ref=args.stockpile,
        source_ref=args.source,
        status=args.status,
        at=_at(args),
    )
    return {"ballast_deliveries": rows, "count": len(rows)}


def _delivery_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.show_delivery(store, args.delivery, at=_at(args))


def _transfer(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.transfer_ballast(
        store,
        args.actor,
        from_stockpile_ref=args.from_stockpile,
        to_stockpile_ref=args.to_stockpile,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        by_ref=args.by,
        reason=args.reason or "",
        at=_at(args),
    )


def _condemn(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.condemn_ballast(
        store,
        args.actor,
        args.stockpile,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _sleepers_receive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.receive_sleepers(
        store,
        args.actor,
        supplier=args.supplier,
        supplier_batch=args.supplier_batch,
        material=args.material,
        treatment=args.treatment,
        length_mm=args.length_mm,
        quantity=args.quantity,
        station_ref=args.station,
        storage_location=args.location,
        received_by_ref=args.by,
        unit_cost_cents=(parse_money_cents(args.unit_cost) if args.unit_cost else 0),
        expected_life_years=args.life_years,
        received_on=parse_date(args.received) if args.received else None,
        notes=args.notes or "",
        at=_at(args),
    )


def _sleepers_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_sleeper_batches(
        store, material=args.material, on=optional_on(args)
    )
    return {"ballast_sleeper_batches": rows, "count": len(rows)}


def _sleepers_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.show_sleeper_batch(store, args.batch, on=optional_on(args))


def _sleepers_scrap(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.scrap_sleepers(
        store,
        args.actor,
        args.batch,
        quantity=args.quantity,
        by_ref=args.by,
        reason=args.reason,
        job_ref=args.job,
        at=_at(args),
    )


def _job_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.plan_job(
        store,
        args.actor,
        title=args.title,
        section_ref=args.section,
        kind=args.kind,
        from_m=args.from_m,
        to_m=args.to_m,
        planned_depth_mm=args.depth_mm,
        possession_start=ballast.parse_moment(args.possession_start),
        possession_end=ballast.parse_moment(args.possession_end),
        supervisor_ref=args.supervisor,
        planned_ballast_kg=_tonnes_or_zero(args.ballast_tonnes),
        planned_sleepers=args.sleepers or 0,
        tolerance_mm=args.tolerance_mm if args.tolerance_mm else 25,
        budget_cents=parse_money_cents(args.budget) if args.budget else 0,
        notes=args.notes or "",
        at=_at(args),
    )


def _job_approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.approve_job(
        store, args.actor, args.job, approved_by_ref=args.by, at=_at(args)
    )


def _job_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.start_job(
        store, args.actor, args.job, started_by_ref=args.by, at=_at(args)
    )


def _job_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.complete_job(
        store,
        args.actor,
        args.job,
        completed_by_ref=args.by,
        overrun_reason=args.overrun_reason or "",
        at=_at(args),
    )


def _job_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.cancel_job(
        store,
        args.actor,
        args.job,
        cancelled_by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _job_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_jobs(
        store, status=args.status, section_ref=args.section, at=_at(args)
    )
    return {"ballast_jobs": rows, "count": len(rows)}


def _job_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.show_job(store, args.job, at=_at(args))


def _job_cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.add_job_cost(
        store,
        args.actor,
        job_ref=args.job,
        kind=args.kind,
        description=args.description,
        amount_cents=parse_money_cents(args.amount),
        recorded_by_ref=args.by,
        supplier=args.supplier or "",
        incurred_on=parse_date(args.incurred) if args.incurred else None,
        notes=args.notes or "",
        at=_at(args),
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.issue_ballast(
        store,
        args.actor,
        job_ref=args.job,
        stockpile_ref=args.stockpile,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        by_ref=args.by,
        at=_at(args),
    )


def _place(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.place_ballast(
        store,
        args.actor,
        job_ref=args.job,
        stockpile_ref=args.stockpile,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        by_ref=args.by,
        at=_at(args),
    )


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.return_ballast(
        store,
        args.actor,
        job_ref=args.job,
        stockpile_ref=args.stockpile,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        by_ref=args.by,
        at=_at(args),
    )


def _waste(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.waste_ballast(
        store,
        args.actor,
        job_ref=args.job,
        stockpile_ref=args.stockpile,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _sleeper_issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.issue_sleepers(
        store,
        args.actor,
        job_ref=args.job,
        batch_ref=args.batch,
        quantity=args.quantity,
        by_ref=args.by,
        at=_at(args),
    )


def _sleeper_install(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.install_sleepers(
        store,
        args.actor,
        job_ref=args.job,
        batch_ref=args.batch,
        quantity=args.quantity,
        by_ref=args.by,
        at=_at(args),
    )


def _sleeper_return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.return_sleepers(
        store,
        args.actor,
        job_ref=args.job,
        batch_ref=args.batch,
        quantity=args.quantity,
        by_ref=args.by,
        at=_at(args),
    )


def _profile_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.record_profile(
        store,
        args.actor,
        job_ref=args.job,
        phase=args.phase,
        readings=_readings(args),
        measured_by_ref=args.by,
        measured_at=(ballast.parse_moment(args.measured) if args.measured else None),
        notes=args.notes or "",
        at=_at(args),
    )


def _profile_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_profiles(store, args.job, phase=args.phase)
    return {"ballast_profiles": rows, "count": len(rows)}


def _profile_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.show_profile(store, args.profile)


def _tamping(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.record_tamping(
        store,
        args.actor,
        job_ref=args.job,
        machine=args.machine,
        operator_ref=args.operator,
        from_offset_m=args.from_offset,
        to_offset_m=args.to_offset,
        lift_mm=args.lift_mm,
        notes=args.notes or "",
        at=_at(args),
    )


def _settlement(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.record_settlement(
        store,
        args.actor,
        job_ref=args.job,
        offset_m=args.offset,
        settlement_mm=args.settlement_mm,
        measured_by_ref=args.by,
        measured_at=(ballast.parse_moment(args.measured) if args.measured else None),
        notes=args.notes or "",
        at=_at(args),
    )


def _excavation(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.record_excavation(
        store,
        args.actor,
        job_ref=args.job,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        depth_mm=args.depth_mm,
        by_ref=args.by,
        notes=args.notes or "",
        at=_at(args),
    )


def _spoil(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.remove_spoil(
        store,
        args.actor,
        job_ref=args.job,
        quantity_kg=parse_tonnes_kg(args.tonnes),
        carrier=args.carrier,
        destination=args.destination,
        waste_transfer_note=args.note,
        removed_by_ref=args.by,
        contaminated=args.contaminated,
        carrier_licence=args.carrier_licence or "",
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        removed_at=(ballast.parse_moment(args.removed) if args.removed else None),
        notes=args.notes or "",
        at=_at(args),
    )


def _stocktake_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.record_stocktake(
        store,
        args.actor,
        stockpile_ref=args.stockpile,
        counted_kg=_tonnes_or_zero(args.counted_tonnes),
        inspector_ref=args.inspector,
        second_checker_ref=args.checker,
        findings=args.findings or "",
        at=_at(args),
    )


def _stocktake_resolve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.resolve_stocktake(
        store,
        args.actor,
        args.stocktake,
        resolved_by_ref=args.by,
        resolution=args.resolution,
        recount_kg=(
            _tonnes_or_zero(args.recount_tonnes)
            if args.recount_tonnes is not None
            else None
        ),
        at=_at(args),
    )


def _stocktake_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_stocktakes(
        store, stockpile_ref=args.stockpile, status=args.status
    )
    return {"ballast_stocktakes": rows, "count": len(rows)}


def _movements(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ballast.list_movements(
        store, stockpile_ref=args.stockpile, job_ref=args.job, kind=args.kind
    )
    return {"ballast_movements": rows, "count": len(rows)}


def _low_stock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.low_stock(store, at=_at(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.due_list(store, at=_at(args))


def _section_history(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.section_history(store, args.section, at=_at(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ballast.report(store, at=_at(args))


def _at_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--at", help="YYYY-MM-DDTHH:MM")


def _by_arg(parser: argparse.ArgumentParser, help_text: str = "person code") -> None:
    parser.add_argument("--by", required=True, help=help_text)


def _job_material_args(
    parser: argparse.ArgumentParser, *, reason: bool = False
) -> None:
    parser.add_argument("job")
    parser.add_argument("--stockpile", required=True, help="stockpile code")
    parser.add_argument("--tonnes", required=True, help="tonnes, e.g. 12.5")
    if reason:
        parser.add_argument("--reason", required=True)
    _by_arg(parser)
    _at_arg(parser)


def _sleeper_job_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("job")
    parser.add_argument("--batch", required=True, help="sleeper batch code")
    parser.add_argument("--quantity", type=int, required=True)
    _by_arg(parser)
    _at_arg(parser)


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("ballast", help="ballast and sleeper renewal")
    sub = cmd.add_subparsers(dest="ballast_command", required=True)

    source_cmd = sub.add_parser("source", help="quarry sources")
    source_sub = source_cmd.add_subparsers(dest="ballast_source_command", required=True)
    add = source_sub.add_parser("add", help="register a quarry source")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--supplier", required=True)
    add.add_argument("--location", required=True)
    add.add_argument("--material", choices=ballast.MATERIALS, required=True)
    add.add_argument("--gradation-min", type=int, required=True, help="mm")
    add.add_argument("--gradation-max", type=int, required=True, help="mm")
    add.add_argument("--max-fines", type=int, help="permille")
    add.add_argument("--price-per-tonne", help="e.g. 18.50")
    add.add_argument("--haul-m", type=int)
    add.add_argument("--notes")
    _at_arg(add)
    add.set_defaults(handler=_source_add)
    approve = source_sub.add_parser("approve", help="approve/renew a source")
    approve.add_argument("source")
    approve.add_argument("--approved", required=True, help="YYYY-MM-DD")
    approve.add_argument("--expires", required=True, help="YYYY-MM-DD")
    _by_arg(approve, "approver person code")
    _at_arg(approve)
    approve.set_defaults(handler=_source_approve)
    suspend = source_sub.add_parser("suspend", help="suspend a source")
    suspend.add_argument("source")
    suspend.add_argument("--reason", required=True)
    _by_arg(suspend)
    _at_arg(suspend)
    suspend.set_defaults(handler=_source_suspend)
    price = source_sub.add_parser("price", help="reset delivered price")
    price.add_argument("source")
    price.add_argument("--price-per-tonne", required=True)
    _by_arg(price)
    _at_arg(price)
    price.set_defaults(handler=_source_price)
    listing = source_sub.add_parser("list", help="list sources")
    listing.add_argument("--status", choices=tuple(ballast.SOURCE_STATUSES))
    listing.add_argument("--on", help="YYYY-MM-DD")
    listing.set_defaults(handler=_source_list)
    show = source_sub.add_parser("show", help="show one source")
    show.add_argument("source")
    show.add_argument("--on", help="YYYY-MM-DD")
    show.set_defaults(handler=_source_show)

    pile_cmd = sub.add_parser("stockpile", help="ballast stockpiles")
    pile_sub = pile_cmd.add_subparsers(dest="ballast_stockpile_command", required=True)
    add = pile_sub.add_parser("add", help="register a stockpile")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--station", required=True, help="station code")
    add.add_argument("--location", required=True)
    add.add_argument("--material", choices=ballast.MATERIALS, required=True)
    add.add_argument("--keeper", required=True, help="person code")
    add.add_argument("--capacity-tonnes", required=True)
    add.add_argument("--min-stock-tonnes")
    add.add_argument("--notes")
    _at_arg(add)
    add.set_defaults(handler=_pile_add)
    listing = pile_sub.add_parser("list", help="list stockpiles")
    listing.add_argument("--status", choices=tuple(ballast.PILE_STATUSES))
    _at_arg(listing)
    listing.set_defaults(handler=_pile_list)
    show = pile_sub.add_parser("show", help="show one stockpile")
    show.add_argument("stockpile")
    _at_arg(show)
    show.set_defaults(handler=_pile_show)
    status = pile_sub.add_parser("status", help="close or reopen a pile")
    status.add_argument("stockpile")
    status.add_argument("status", choices=tuple(ballast.PILE_STATUSES))
    status.add_argument("--reason")
    _at_arg(status)
    status.set_defaults(handler=_pile_status)
    limits = pile_sub.add_parser("limits", help="reset minimum/capacity")
    limits.add_argument("stockpile")
    limits.add_argument("--min-stock-tonnes", required=True)
    limits.add_argument("--capacity-tonnes")
    _by_arg(limits)
    _at_arg(limits)
    limits.set_defaults(handler=_pile_limits)

    delivery_cmd = sub.add_parser("delivery", help="weighbridge deliveries")
    delivery_sub = delivery_cmd.add_subparsers(
        dest="ballast_delivery_command", required=True
    )
    book = delivery_sub.add_parser("book", help="book a load in")
    book.add_argument("--source", required=True, help="source code")
    book.add_argument("--stockpile", required=True, help="stockpile code")
    book.add_argument("--ticket", required=True, help="weighbridge ticket")
    book.add_argument("--vehicle", required=True, help="registration")
    book.add_argument("--gross-kg", type=int, required=True)
    book.add_argument("--tare-kg", type=int, required=True)
    book.add_argument("--contamination", type=int, help="permille")
    book.add_argument("--delivered", help="YYYY-MM-DDTHH:MM")
    book.add_argument("--notes")
    _by_arg(book, "receiver person code")
    _at_arg(book)
    book.set_defaults(handler=_delivery_book)
    decide = delivery_sub.add_parser("decide", help="accept or reject a load")
    decide.add_argument("delivery")
    decide.add_argument("decision", choices=("accepted", "rejected"))
    decide.add_argument("--reason")
    _by_arg(decide)
    _at_arg(decide)
    decide.set_defaults(handler=_delivery_decide)
    listing = delivery_sub.add_parser("list", help="list deliveries")
    listing.add_argument("--stockpile")
    listing.add_argument("--source")
    listing.add_argument("--status", choices=ballast.DELIVERY_STATUSES)
    _at_arg(listing)
    listing.set_defaults(handler=_delivery_list)
    show = delivery_sub.add_parser("show", help="show one delivery")
    show.add_argument("delivery")
    _at_arg(show)
    show.set_defaults(handler=_delivery_show)

    transfer = sub.add_parser("transfer", help="move stone pile to pile")
    transfer.add_argument("--from", dest="from_stockpile", required=True)
    transfer.add_argument("--to", dest="to_stockpile", required=True)
    transfer.add_argument("--tonnes", required=True)
    transfer.add_argument("--reason")
    _by_arg(transfer)
    _at_arg(transfer)
    transfer.set_defaults(handler=_transfer)
    condemn = sub.add_parser("condemn", help="write off contaminated stone")
    condemn.add_argument("stockpile")
    condemn.add_argument("--tonnes", required=True)
    condemn.add_argument("--reason", required=True)
    _by_arg(condemn)
    _at_arg(condemn)
    condemn.set_defaults(handler=_condemn)

    sleepers_cmd = sub.add_parser("sleepers", help="sleeper batches")
    sleepers_sub = sleepers_cmd.add_subparsers(
        dest="ballast_sleepers_command", required=True
    )
    receive = sleepers_sub.add_parser("receive", help="book a batch in")
    receive.add_argument("--supplier", required=True)
    receive.add_argument("--supplier-batch", required=True)
    receive.add_argument("--material", choices=ballast.SLEEPER_MATERIALS, required=True)
    receive.add_argument("--treatment", required=True)
    receive.add_argument("--length-mm", type=int, required=True)
    receive.add_argument("--quantity", type=int, required=True)
    receive.add_argument("--station", required=True, help="station code")
    receive.add_argument("--location", required=True)
    receive.add_argument("--unit-cost", help="cost per sleeper")
    receive.add_argument("--life-years", type=int)
    receive.add_argument("--received", help="YYYY-MM-DD")
    receive.add_argument("--notes")
    _by_arg(receive, "receiver person code")
    _at_arg(receive)
    receive.set_defaults(handler=_sleepers_receive)
    listing = sleepers_sub.add_parser("list", help="list sleeper batches")
    listing.add_argument("--material", choices=ballast.SLEEPER_MATERIALS)
    listing.add_argument("--on", help="YYYY-MM-DD")
    listing.set_defaults(handler=_sleepers_list)
    show = sleepers_sub.add_parser("show", help="show one sleeper batch")
    show.add_argument("batch")
    show.add_argument("--on", help="YYYY-MM-DD")
    show.set_defaults(handler=_sleepers_show)
    scrap = sleepers_sub.add_parser("scrap", help="scrap sleepers")
    scrap.add_argument("batch")
    scrap.add_argument("--quantity", type=int, required=True)
    scrap.add_argument("--reason", required=True)
    scrap.add_argument("--job", help="job code, if scrapped from a job")
    _by_arg(scrap)
    _at_arg(scrap)
    scrap.set_defaults(handler=_sleepers_scrap)

    job_cmd = sub.add_parser("job", help="renewal jobs and possessions")
    job_sub = job_cmd.add_subparsers(dest="ballast_job_command", required=True)
    plan = job_sub.add_parser("plan", help="plan a renewal job")
    plan.add_argument("title")
    plan.add_argument("--section", required=True, help="section code")
    plan.add_argument("--kind", choices=ballast.JOB_KINDS, required=True)
    plan.add_argument("--from-m", type=int, required=True)
    plan.add_argument("--to-m", type=int, required=True)
    plan.add_argument("--depth-mm", type=int, required=True)
    plan.add_argument("--possession-start", required=True)
    plan.add_argument("--possession-end", required=True)
    plan.add_argument("--supervisor", required=True, help="person code")
    plan.add_argument("--ballast-tonnes")
    plan.add_argument("--sleepers", type=int)
    plan.add_argument("--tolerance-mm", type=int)
    plan.add_argument("--budget", help="e.g. 25000.00")
    plan.add_argument("--notes")
    _at_arg(plan)
    plan.set_defaults(handler=_job_plan)
    for name, help_text, handler in (
        ("approve", "approve a job", _job_approve),
        ("start", "take the possession", _job_start),
    ):
        parser = job_sub.add_parser(name, help=help_text)
        parser.add_argument("job")
        _by_arg(parser)
        _at_arg(parser)
        parser.set_defaults(handler=handler)
    complete = job_sub.add_parser("complete", help="sign a job off")
    complete.add_argument("job")
    complete.add_argument("--overrun-reason")
    _by_arg(complete, "sign-off person code")
    _at_arg(complete)
    complete.set_defaults(handler=_job_complete)
    cancel = job_sub.add_parser("cancel", help="cancel a job")
    cancel.add_argument("job")
    cancel.add_argument("--reason", required=True)
    _by_arg(cancel)
    _at_arg(cancel)
    cancel.set_defaults(handler=_job_cancel)
    listing = job_sub.add_parser("list", help="list jobs")
    listing.add_argument("--status", choices=tuple(ballast.JOB_STATUSES))
    listing.add_argument("--section")
    _at_arg(listing)
    listing.set_defaults(handler=_job_list)
    show = job_sub.add_parser("show", help="show one job in full")
    show.add_argument("job")
    _at_arg(show)
    show.set_defaults(handler=_job_show)
    cost = job_sub.add_parser("cost", help="record a direct job cost")
    cost.add_argument("job")
    cost.add_argument("--kind", choices=ballast.COST_KINDS, required=True)
    cost.add_argument("--description", required=True)
    cost.add_argument("--amount", required=True)
    cost.add_argument("--supplier")
    cost.add_argument("--incurred", help="YYYY-MM-DD")
    cost.add_argument("--notes")
    _by_arg(cost)
    _at_arg(cost)
    cost.set_defaults(handler=_job_cost)

    for name, help_text, handler, reason in (
        ("issue", "issue stone to a job", _issue, False),
        ("place", "place issued stone", _place, False),
        ("return", "return surplus stone", _return, False),
        ("waste", "write issued stone off", _waste, True),
    ):
        parser = sub.add_parser(name, help=help_text)
        _job_material_args(parser, reason=reason)
        parser.set_defaults(handler=handler)
    for name, help_text, handler in (
        ("sleeper-issue", "issue sleepers to a job", _sleeper_issue),
        ("sleeper-install", "install issued sleepers", _sleeper_install),
        ("sleeper-return", "return surplus sleepers", _sleeper_return),
    ):
        parser = sub.add_parser(name, help=help_text)
        _sleeper_job_args(parser)
        parser.set_defaults(handler=handler)

    profile_cmd = sub.add_parser("profile", help="depth profiles")
    profile_sub = profile_cmd.add_subparsers(
        dest="ballast_profile_command", required=True
    )
    record = profile_sub.add_parser("record", help="record a profile")
    record.add_argument("job")
    record.add_argument("--phase", choices=ballast.PROFILE_PHASES, required=True)
    record.add_argument(
        "--reading",
        action="append",
        required=True,
        help="OFFSET:DEPTH:CROSS:SHOULDER, repeated",
    )
    record.add_argument("--measured", help="YYYY-MM-DDTHH:MM")
    record.add_argument("--notes")
    _by_arg(record, "measurer person code")
    _at_arg(record)
    record.set_defaults(handler=_profile_record)
    listing = profile_sub.add_parser("list", help="list a job's profiles")
    listing.add_argument("job")
    listing.add_argument("--phase", choices=ballast.PROFILE_PHASES)
    listing.set_defaults(handler=_profile_list)
    show = profile_sub.add_parser("show", help="show one profile")
    show.add_argument("profile")
    show.set_defaults(handler=_profile_show)

    tamping = sub.add_parser("tamping", help="record a tamping pass")
    tamping.add_argument("job")
    tamping.add_argument("--machine", required=True)
    tamping.add_argument("--operator", required=True, help="person code")
    tamping.add_argument("--from-offset", type=int, required=True)
    tamping.add_argument("--to-offset", type=int, required=True)
    tamping.add_argument("--lift-mm", type=int, required=True)
    tamping.add_argument("--notes")
    _at_arg(tamping)
    tamping.set_defaults(handler=_tamping)
    settlement = sub.add_parser("settlement", help="record settlement")
    settlement.add_argument("job")
    settlement.add_argument("--offset", type=int, required=True)
    settlement.add_argument("--settlement-mm", type=int, required=True)
    settlement.add_argument("--measured", help="YYYY-MM-DDTHH:MM")
    settlement.add_argument("--notes")
    _by_arg(settlement, "measurer person code")
    _at_arg(settlement)
    settlement.set_defaults(handler=_settlement)
    excavation = sub.add_parser("excavation", help="record fouled stone dug")
    excavation.add_argument("job")
    excavation.add_argument("--tonnes", required=True)
    excavation.add_argument("--depth-mm", type=int, required=True)
    excavation.add_argument("--notes")
    _by_arg(excavation)
    _at_arg(excavation)
    excavation.set_defaults(handler=_excavation)
    spoil = sub.add_parser("spoil", help="send a spoil load away")
    spoil.add_argument("job")
    spoil.add_argument("--tonnes", required=True)
    spoil.add_argument("--carrier", required=True)
    spoil.add_argument("--destination", required=True)
    spoil.add_argument("--note", required=True, help="waste transfer note")
    spoil.add_argument("--contaminated", action="store_true")
    spoil.add_argument("--carrier-licence")
    spoil.add_argument("--cost")
    spoil.add_argument("--removed", help="YYYY-MM-DDTHH:MM")
    spoil.add_argument("--notes")
    _by_arg(spoil)
    _at_arg(spoil)
    spoil.set_defaults(handler=_spoil)

    stocktake_cmd = sub.add_parser("stocktake", help="pile stocktakes")
    stocktake_sub = stocktake_cmd.add_subparsers(
        dest="ballast_stocktake_command", required=True
    )
    record = stocktake_sub.add_parser("record", help="count a pile")
    record.add_argument("stockpile")
    record.add_argument("--counted-tonnes", required=True)
    record.add_argument("--inspector", required=True, help="person code")
    record.add_argument("--checker", required=True, help="person code")
    record.add_argument("--findings")
    _at_arg(record)
    record.set_defaults(handler=_stocktake_record)
    resolve = stocktake_sub.add_parser("resolve", help="settle a discrepancy")
    resolve.add_argument("stocktake")
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--recount-tonnes")
    _by_arg(resolve)
    _at_arg(resolve)
    resolve.set_defaults(handler=_stocktake_resolve)
    listing = stocktake_sub.add_parser("list", help="list stocktakes")
    listing.add_argument("--stockpile")
    listing.add_argument("--status", choices=("open", "closed", "resolved"))
    listing.set_defaults(handler=_stocktake_list)

    movements = sub.add_parser("movements", help="the movement ledger")
    movements.add_argument("--stockpile")
    movements.add_argument("--job")
    movements.add_argument("--kind", choices=ballast.MOVEMENT_KINDS)
    movements.set_defaults(handler=_movements)
    low = sub.add_parser("low-stock", help="piles/batches below minimum")
    _at_arg(low)
    low.set_defaults(handler=_low_stock)
    due = sub.add_parser("due", help="everything the book wants done")
    _at_arg(due)
    due.set_defaults(handler=_due)
    history = sub.add_parser("section-history", help="renewal history of one section")
    history.add_argument("section")
    _at_arg(history)
    history.set_defaults(handler=_section_history)
    report = sub.add_parser("report", help="the whole materials book")
    _at_arg(report)
    report.set_defaults(handler=_report)
