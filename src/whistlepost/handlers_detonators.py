"""CLI handlers for detonators (fog signals) and the explosives book."""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import Any

from . import detonators
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return detonators.parse_moment(value) if value else None


def _counts(args: argparse.Namespace) -> dict[str, int]:
    """Parse repeated --count BATCH=N into the stocktake dict."""
    counts: dict[str, int] = {}
    for item in args.count or []:
        code, sep, number = item.partition("=")
        if not sep or not code.strip():
            raise ValidationError(f"count must look like BATCH=N: {item!r}")
        try:
            counts[code.strip().upper()] = int(number)
        except ValueError as exc:
            raise ValidationError(f"count must look like BATCH=N: {item!r}") from exc
    return counts


def _store_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.add_store(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        station_ref=args.station,
        location=args.location,
        keeper_ref=args.keeper,
        min_stock=args.min_stock if args.min_stock is not None else 24,
        capacity=args.capacity if args.capacity is not None else 500,
        inspection_interval_days=(
            args.inspection_days if args.inspection_days is not None else 30
        ),
        notes=args.notes or "",
        at=_at(args),
    )


def _store_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_stores(store, status=args.status, at=_at(args))
    return {"detonator_stores": rows, "count": len(rows)}


def _store_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.show_store(store, args.store, at=_at(args))


def _store_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.set_store_status(
        store,
        args.actor,
        args.store,
        args.status,
        reason=args.reason or "",
        at=_at(args),
    )


def _store_minimum(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.set_minimum(
        store,
        args.actor,
        args.store,
        min_stock=args.min_stock,
        by_ref=args.by,
        capacity=args.capacity,
        at=_at(args),
    )


def _receive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.receive_batch(
        store,
        args.actor,
        store_ref=args.store,
        supplier=args.supplier,
        supplier_batch=args.supplier_batch,
        quantity=args.quantity,
        manufactured_on=parse_date(args.manufactured),
        expires_on=parse_date(args.expires),
        received_by_ref=args.by,
        unit_cost_cents=(parse_money_cents(args.unit_cost) if args.unit_cost else 0),
        notes=args.notes or "",
        at=_at(args),
    )


def _batches(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_batches(
        store, store_ref=args.store, status=args.status, at=_at(args)
    )
    return {"detonator_batches": rows, "count": len(rows)}


def _batch(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.show_batch(store, args.batch, at=_at(args))


def _transfer(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.transfer(
        store,
        args.actor,
        batch_ref=args.batch,
        from_store_ref=args.from_store,
        to_store_ref=args.to_store,
        quantity=args.quantity,
        by_ref=args.by,
        reason=args.reason or "",
        at=_at(args),
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.issue(
        store,
        args.actor,
        batch_ref=args.batch,
        store_ref=args.store,
        quantity=args.quantity,
        issued_by_ref=args.by,
        custodian_ref=args.custodian,
        person_ref=args.person,
        signal_box_ref=args.signal_box,
        locomotive_ref=args.locomotive,
        purpose=args.purpose,
        due_back_on=parse_date(args.due_back) if args.due_back else None,
        notes=args.notes or "",
        at=_at(args),
    )


def _issues(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_issues(
        store,
        holder_kind=args.holder_kind,
        custodian_ref=args.custodian,
        open_only=args.open,
        at=_at(args),
    )
    return {"detonator_issues": rows, "count": len(rows)}


def _show_issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.show_issue(store, args.issue, at=_at(args))


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.return_stock(
        store,
        args.actor,
        args.issue,
        quantity=args.quantity,
        by_ref=args.by,
        condition=args.condition,
        notes=args.notes or "",
        at=_at(args),
    )


def _lost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.report_lost(
        store,
        args.actor,
        args.issue,
        quantity=args.quantity,
        by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _place(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.place(
        store,
        args.actor,
        issue_ref=args.issue,
        quantity=args.quantity,
        placed_by_ref=args.by,
        purpose=args.purpose,
        station_ref=args.station,
        section_ref=args.section,
        milepost_m=args.milepost,
        weather_observation_ref=args.weather,
        notes=args.notes or "",
        at=_at(args),
    )


def _explode(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.record_explosion(
        store,
        args.actor,
        args.use,
        by_ref=args.by,
        quantity=args.quantity,
        notes=args.notes or "",
        at=_at(args),
    )


def _misfire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.record_misfire(
        store,
        args.actor,
        args.use,
        by_ref=args.by,
        quantity=args.quantity,
        notes=args.notes or "",
        at=_at(args),
    )


def _recover(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.recover_misfire(
        store,
        args.actor,
        args.use,
        by_ref=args.by,
        notes=args.notes or "",
        at=_at(args),
    )


def _remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.remove_unused(
        store,
        args.actor,
        args.use,
        by_ref=args.by,
        quantity=args.quantity,
        notes=args.notes or "",
        at=_at(args),
    )


def _uses(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_uses(
        store, status=args.status, issue_ref=args.issue, at=_at(args)
    )
    return {"detonator_uses": rows, "count": len(rows)}


def _show_use(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.show_use(store, args.use, at=_at(args))


def _quarantine(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.quarantine_stock(
        store,
        args.actor,
        batch_ref=args.batch,
        store_ref=args.store,
        quantity=args.quantity,
        reason=args.reason,
        by_ref=args.by,
        notes=args.notes or "",
        at=_at(args),
    )


def _quarantine_expired(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.quarantine_expired(
        store, args.actor, by_ref=args.by, store_ref=args.store, at=_at(args)
    )


def _release(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.release_quarantine(
        store,
        args.actor,
        args.quarantine,
        by_ref=args.by,
        quantity=args.quantity,
        reason=args.reason or "",
        at=_at(args),
    )


def _quarantines(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_quarantines(
        store, reason=args.reason, open_only=args.open, at=_at(args)
    )
    return {"detonator_quarantines": rows, "count": len(rows)}


def _plan_disposal(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.plan_disposal(
        store,
        args.actor,
        quarantine_ref=args.quarantine,
        quantity=args.quantity,
        method=args.method,
        authorised_by_ref=args.authorised_by,
        witness_ref=args.witness,
        planned_for=parse_date(args.planned_for),
        notes=args.notes or "",
        at=_at(args),
    )


def _complete_disposal(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.complete_disposal(
        store,
        args.actor,
        args.disposal,
        by_ref=args.by,
        certificate_ref=args.certificate,
        at=_at(args),
    )


def _cancel_disposal(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.cancel_disposal(
        store, args.actor, args.disposal, reason=args.reason, at=_at(args)
    )


def _disposals(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_disposals(store, status=args.status, at=_at(args))
    return {"detonator_disposals": rows, "count": len(rows)}


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.record_inspection(
        store,
        args.actor,
        store_ref=args.store,
        inspector_ref=args.by,
        security_ok=not args.security_fail,
        signage_ok=not args.signage_fail,
        segregation_ok=not args.segregation_fail,
        dry_ok=not args.dry_fail,
        findings=args.findings or "",
        at=_at(args),
    )


def _stocktake(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.record_stocktake(
        store,
        args.actor,
        store_ref=args.store,
        inspector_ref=args.by,
        second_checker_ref=args.second_checker,
        counts=_counts(args),
        findings=args.findings or "",
        at=_at(args),
    )


def _resolve_stocktake(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.resolve_stocktake(
        store,
        args.actor,
        args.inspection,
        by_ref=args.by,
        resolution=args.resolution,
        at=_at(args),
    )


def _inspections(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_inspections(
        store, store_ref=args.store, kind=args.kind, at=_at(args)
    )
    return {"detonator_inspections": rows, "count": len(rows)}


def _movements(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = detonators.list_movements(
        store,
        batch_ref=args.batch,
        store_ref=args.store,
        issue_ref=args.issue,
        kind=args.kind,
        on=optional_on(args),
    )
    return {"detonator_movements": rows, "count": len(rows)}


def _low_stock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.low_stock(store, at=_at(args))


def _compliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.compliance(store, args.store, at=_at(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.due_list(store, at=_at(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return detonators.report(store, at=_at(args))


def _at_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--at", help="YYYY-MM-DDTHH:MM")


def _by_arg(parser: argparse.ArgumentParser, help_text: str = "person code") -> None:
    parser.add_argument("--by", required=True, help=help_text)


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "detonator", help="detonators (fog signals) and the explosives book"
    )
    sub = cmd.add_subparsers(dest="detonator_command", required=True)

    store_cmd = sub.add_parser("store", help="explosives stores")
    store_sub = store_cmd.add_subparsers(dest="detonator_store_command", required=True)
    add = store_sub.add_parser("add", help="register an explosives store")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--station", required=True, help="station code")
    add.add_argument("--location", required=True, help="room/cabinet")
    add.add_argument("--keeper", required=True, help="person code")
    add.add_argument("--min-stock", type=int)
    add.add_argument("--capacity", type=int)
    add.add_argument("--inspection-days", type=int)
    add.add_argument("--notes")
    _at_arg(add)
    add.set_defaults(handler=_store_add)

    listing = store_sub.add_parser("list", help="list explosives stores")
    listing.add_argument("--status", choices=tuple(detonators.STORE_STATUSES))
    _at_arg(listing)
    listing.set_defaults(handler=_store_list)

    show = store_sub.add_parser("show", help="show one store in full")
    show.add_argument("store")
    _at_arg(show)
    show.set_defaults(handler=_store_show)

    status = store_sub.add_parser("status", help="close or reopen a store")
    status.add_argument("store")
    status.add_argument("status", choices=tuple(detonators.STORE_STATUSES))
    status.add_argument("--reason")
    _at_arg(status)
    status.set_defaults(handler=_store_status)

    minimum = store_sub.add_parser("minimum", help="reset minimum stock / capacity")
    minimum.add_argument("store")
    minimum.add_argument("--min-stock", type=int, required=True)
    minimum.add_argument("--capacity", type=int)
    _by_arg(minimum)
    _at_arg(minimum)
    minimum.set_defaults(handler=_store_minimum)

    receive = sub.add_parser("receive", help="book a batch into a store")
    receive.add_argument("store")
    receive.add_argument("--supplier", required=True)
    receive.add_argument("--supplier-batch", required=True)
    receive.add_argument("--quantity", type=int, required=True)
    receive.add_argument("--manufactured", required=True, help="YYYY-MM-DD")
    receive.add_argument("--expires", required=True, help="YYYY-MM-DD")
    receive.add_argument("--unit-cost", help="cost per detonator")
    _by_arg(receive, "receiver person code")
    receive.add_argument("--notes")
    _at_arg(receive)
    receive.set_defaults(handler=_receive)

    batches = sub.add_parser("batches", help="list batches")
    batches.add_argument("--store")
    batches.add_argument("--status", choices=("active", "expired", "exhausted"))
    _at_arg(batches)
    batches.set_defaults(handler=_batches)

    batch = sub.add_parser("batch", help="show one batch and its ledger")
    batch.add_argument("batch")
    _at_arg(batch)
    batch.set_defaults(handler=_batch)

    transfer = sub.add_parser("transfer", help="move stock between stores")
    transfer.add_argument("batch")
    transfer.add_argument("--from", dest="from_store", required=True)
    transfer.add_argument("--to", dest="to_store", required=True)
    transfer.add_argument("--quantity", type=int, required=True)
    _by_arg(transfer)
    transfer.add_argument("--reason")
    _at_arg(transfer)
    transfer.set_defaults(handler=_transfer)

    issue = sub.add_parser("issue", help="issue to a person, signal box or locomotive")
    issue.add_argument("batch")
    issue.add_argument("--store", required=True)
    issue.add_argument("--quantity", type=int, required=True)
    issue.add_argument("--person", help="person code")
    issue.add_argument("--signal-box", help="signal box asset code")
    issue.add_argument("--locomotive", help="locomotive number")
    issue.add_argument("--custodian", help="custodian person code")
    issue.add_argument(
        "--purpose",
        choices=detonators.ISSUE_PURPOSES,
        default="standing_stock",
    )
    issue.add_argument("--due-back", help="YYYY-MM-DD")
    _by_arg(issue, "issuer person code")
    issue.add_argument("--notes")
    _at_arg(issue)
    issue.set_defaults(handler=_issue)

    issues = sub.add_parser("issues", help="list issues")
    issues.add_argument("--holder-kind", choices=detonators.HOLDER_KINDS)
    issues.add_argument("--custodian")
    issues.add_argument("--open", action="store_true")
    _at_arg(issues)
    issues.set_defaults(handler=_issues)

    show_issue = sub.add_parser("show-issue", help="show one issue in full")
    show_issue.add_argument("issue")
    _at_arg(show_issue)
    show_issue.set_defaults(handler=_show_issue)

    ret = sub.add_parser("return", help="take detonators back")
    ret.add_argument("issue")
    ret.add_argument("--quantity", type=int, required=True)
    ret.add_argument(
        "--condition", choices=detonators.RETURN_CONDITIONS, default="good"
    )
    _by_arg(ret)
    ret.add_argument("--notes")
    _at_arg(ret)
    ret.set_defaults(handler=_return)

    lost = sub.add_parser("lost", help="write off lost detonators")
    lost.add_argument("issue")
    lost.add_argument("--quantity", type=int, required=True)
    lost.add_argument("--reason", required=True)
    _by_arg(lost)
    _at_arg(lost)
    lost.set_defaults(handler=_lost)

    place = sub.add_parser("place", help="clip detonators to the rail")
    place.add_argument("issue")
    place.add_argument("--quantity", type=int, required=True)
    place.add_argument("--purpose", choices=detonators.USE_PURPOSES, required=True)
    place.add_argument("--station")
    place.add_argument("--section")
    place.add_argument("--milepost", type=int, help="metres")
    place.add_argument("--weather", help="fog observation code")
    _by_arg(place, "placer person code")
    place.add_argument("--notes")
    _at_arg(place)
    place.set_defaults(handler=_place)

    for name, help_text, handler in (
        ("explode", "record detonators fired", _explode),
        ("misfire", "record detonators that failed to fire", _misfire),
        ("remove", "take unfired detonators off the rail", _remove),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("use")
        parser.add_argument("--quantity", type=int)
        _by_arg(parser)
        parser.add_argument("--notes")
        _at_arg(parser)
        parser.set_defaults(handler=handler)

    recover = sub.add_parser(
        "recover-misfire", help="recover a misfire into quarantine"
    )
    recover.add_argument("use")
    _by_arg(recover)
    recover.add_argument("--notes")
    _at_arg(recover)
    recover.set_defaults(handler=_recover)

    uses = sub.add_parser("uses", help="list placings")
    uses.add_argument("--status", choices=detonators.USE_STATUSES)
    uses.add_argument("--issue")
    _at_arg(uses)
    uses.set_defaults(handler=_uses)

    show_use = sub.add_parser("show-use", help="show one placing")
    show_use.add_argument("use")
    _at_arg(show_use)
    show_use.set_defaults(handler=_show_use)

    quarantine = sub.add_parser("quarantine", help="quarantine shelf stock")
    quarantine.add_argument("batch")
    quarantine.add_argument("--store", required=True)
    quarantine.add_argument("--quantity", type=int, required=True)
    quarantine.add_argument(
        "--reason", choices=detonators.QUARANTINE_REASONS, required=True
    )
    _by_arg(quarantine)
    quarantine.add_argument("--notes")
    _at_arg(quarantine)
    quarantine.set_defaults(handler=_quarantine)

    sweep = sub.add_parser(
        "quarantine-expired", help="sweep expired shelf stock to quarantine"
    )
    sweep.add_argument("--store")
    _by_arg(sweep)
    _at_arg(sweep)
    sweep.set_defaults(handler=_quarantine_expired)

    release = sub.add_parser("release", help="release a quarantine lot")
    release.add_argument("quarantine")
    release.add_argument("--quantity", type=int)
    release.add_argument("--reason", required=True)
    _by_arg(release)
    _at_arg(release)
    release.set_defaults(handler=_release)

    quarantines = sub.add_parser("quarantines", help="list quarantine lots")
    quarantines.add_argument("--reason", choices=detonators.QUARANTINE_REASONS)
    quarantines.add_argument("--open", action="store_true")
    _at_arg(quarantines)
    quarantines.set_defaults(handler=_quarantines)

    plan = sub.add_parser("plan-disposal", help="plan a witnessed disposal")
    plan.add_argument("quarantine")
    plan.add_argument("--quantity", type=int, required=True)
    plan.add_argument("--method", choices=detonators.DISPOSAL_METHODS, required=True)
    plan.add_argument("--authorised-by", required=True, help="person code")
    plan.add_argument("--witness", required=True, help="person code")
    plan.add_argument("--planned-for", required=True, help="YYYY-MM-DD")
    plan.add_argument("--notes")
    _at_arg(plan)
    plan.set_defaults(handler=_plan_disposal)

    complete = sub.add_parser("complete-disposal", help="complete a planned disposal")
    complete.add_argument("disposal")
    complete.add_argument("--certificate", required=True)
    _by_arg(complete, "authoriser person code")
    _at_arg(complete)
    complete.set_defaults(handler=_complete_disposal)

    cancel = sub.add_parser("cancel-disposal", help="cancel a disposal plan")
    cancel.add_argument("disposal")
    cancel.add_argument("--reason", required=True)
    _at_arg(cancel)
    cancel.set_defaults(handler=_cancel_disposal)

    disposals = sub.add_parser("disposals", help="list disposals")
    disposals.add_argument("--status", choices=tuple(detonators.DISPOSAL_STATUSES))
    _at_arg(disposals)
    disposals.set_defaults(handler=_disposals)

    inspect = sub.add_parser("inspect", help="periodic store inspection")
    inspect.add_argument("store")
    _by_arg(inspect, "inspector person code")
    inspect.add_argument("--security-fail", action="store_true")
    inspect.add_argument("--signage-fail", action="store_true")
    inspect.add_argument("--segregation-fail", action="store_true")
    inspect.add_argument("--dry-fail", action="store_true")
    inspect.add_argument("--findings")
    _at_arg(inspect)
    inspect.set_defaults(handler=_inspect)

    stocktake = sub.add_parser("stocktake", help="count the shelf")
    stocktake.add_argument("store")
    _by_arg(stocktake, "counter person code")
    stocktake.add_argument("--second-checker", required=True)
    stocktake.add_argument(
        "--count", action="append", required=True, help="BATCH=N, repeat"
    )
    stocktake.add_argument("--findings")
    _at_arg(stocktake)
    stocktake.set_defaults(handler=_stocktake)

    resolve = sub.add_parser("resolve-stocktake", help="settle a stocktake discrepancy")
    resolve.add_argument("inspection")
    resolve.add_argument("--resolution", required=True)
    _by_arg(resolve, "station master person code")
    _at_arg(resolve)
    resolve.set_defaults(handler=_resolve_stocktake)

    inspections = sub.add_parser("inspections", help="list inspections")
    inspections.add_argument("--store")
    inspections.add_argument("--kind", choices=detonators.INSPECTION_KINDS)
    _at_arg(inspections)
    inspections.set_defaults(handler=_inspections)

    movements = sub.add_parser("movements", help="the movement ledger")
    movements.add_argument("--batch")
    movements.add_argument("--store")
    movements.add_argument("--issue")
    movements.add_argument("--kind", choices=detonators.MOVEMENT_KINDS)
    movements.add_argument("--on", help="movement date")
    movements.set_defaults(handler=_movements)

    low = sub.add_parser("low-stock", help="stores below minimum stock")
    _at_arg(low)
    low.set_defaults(handler=_low_stock)

    compliance = sub.add_parser("compliance", help="one store's compliance")
    compliance.add_argument("store")
    _at_arg(compliance)
    compliance.set_defaults(handler=_compliance)

    due = sub.add_parser("due", help="everything the book wants done")
    _at_arg(due)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="the whole explosives book")
    _at_arg(report)
    report.set_defaults(handler=_report)
