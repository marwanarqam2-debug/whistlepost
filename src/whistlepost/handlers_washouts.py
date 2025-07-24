"""CLI handlers for boiler washout jobs and boiler-water treatment."""

from __future__ import annotations

import argparse
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from . import washouts
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return washouts.parse_moment(value) if value else None


def _tenths(text: str | None, what: str) -> int | None:
    """Parse a one-decimal measure ('10.5') into integer tenths."""
    if text is None:
        return None
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid {what}: {text!r}") from exc
    tenths = value * 10
    if not value.is_finite() or tenths != tenths.to_integral_value():
        raise ValidationError(f"{what} is finer than 0.1: {text!r}")
    return int(tenths)


def _grams(text: str | None) -> int:
    """Parse kilograms ('2.5') into whole grams."""
    if text is None:
        return 0
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid dose kg: {text!r}") from exc
    grams = value * 1000
    if not value.is_finite() or grams != grams.to_integral_value():
        raise ValidationError(f"dose is finer than 1g: {text!r}")
    return int(grams)


def _plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.plan_job(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        planned_by_ref=args.by,
        lead_ref=args.lead,
        planned_for=parse_date(args.for_date),
        reason=args.reason or "",
        notes=args.notes or "",
        at=_at(args),
    )


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.cancel_job(
        store, args.actor, args.job, reason=args.reason, at=_at(args)
    )


def _drain(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.drain(store, args.actor, args.job, by_ref=args.by, at=_at(args))


def _plugs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.remove_plugs(
        store, args.actor, args.job, by_ref=args.by, at=_at(args)
    )


def _wash(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.wash(store, args.actor, args.job, by_ref=args.by, at=_at(args))


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.inspect(store, args.actor, args.job, by_ref=args.by, at=_at(args))


def _finding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.record_finding(
        store,
        args.actor,
        args.job,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        found_by_ref=args.by,
        scale_mm_tenths=_tenths(args.scale_mm, "scale mm"),
        raise_defect=args.raise_defect,
        at=_at(args),
    )


def _resolve_finding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.resolve_finding(
        store,
        args.actor,
        args.finding,
        resolution=args.resolution,
        resolved_by_ref=args.by,
        at=_at(args),
    )


def _refill(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.refill(store, args.actor, args.job, by_ref=args.by, at=_at(args))


def _steam_test(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.steam_test(
        store,
        args.actor,
        args.job,
        by_ref=args.by,
        pressure_psi=args.pressure_psi,
        leaks_found=args.leaks or 0,
        at=_at(args),
    )


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.return_to_service(
        store, args.actor, args.job, by_ref=args.by, at=_at(args)
    )


def _water_test(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    ph_tenths = _tenths(args.ph, "pH")
    return washouts.record_water_test(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        tested_by_ref=args.by,
        tds_ppm=args.tds,
        ph_tenths=ph_tenths if ph_tenths is not None else -1,
        hardness_mg_l=args.hardness,
        sample_point=args.sample_point,
        chemical=args.chemical or "",
        dose_g=_grams(args.dose_kg),
        job_ref=args.job,
        notes=args.notes or "",
        at=_at(args),
    )


def _water_tests(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = washouts.list_water_tests(
        store,
        locomotive_ref=args.locomotive,
        verdict=args.verdict,
        on=optional_on(args),
    )
    return {"water_tests": rows, "count": len(rows)}


def _cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.record_cost(
        store,
        args.actor,
        args.job,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount) if args.amount else None,
        labour_minutes=args.labour_minutes,
        rate_cents_per_hour=(parse_money_cents(args.rate) if args.rate else None),
        chemical_kg_tenths=_tenths(args.chemical_kg, "chemical kg"),
        price_cents_per_kg=(
            parse_money_cents(args.price_kg) if args.price_kg else None
        ),
        water_litres=args.water_litres,
        price_cents_per_kl=(
            parse_money_cents(args.price_kl) if args.price_kl else None
        ),
        incurred_on=parse_date(args.date) if args.date else None,
        reference=args.reference or "",
        notes=args.notes or "",
        at=_at(args),
    )


def _log(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.log_note(
        store,
        args.actor,
        args.job,
        summary=args.summary,
        by_ref=args.by,
        at=_at(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = washouts.list_jobs(
        store,
        status=args.status,
        locomotive_ref=args.locomotive,
        on=optional_on(args),
        now=_at(args),
    )
    return {"washout_jobs": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.show_job(store, args.job, now=_at(args))


def _compliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.compliance(store, args.job, now=_at(args))


def _costs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.costs_summary(store, args.job, now=_at(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    if args.locomotive:
        return washouts.locomotive_due(store, args.locomotive, on=optional_on(args))
    return washouts.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return washouts.report(store, on=optional_on(args))


def _stage_parser(
    sub: argparse._SubParsersAction[Any], name: str, help_text: str, handler: Any
) -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = sub.add_parser(name, help=help_text)
    parser.add_argument("job")
    parser.add_argument("--by", required=True, help="person code")
    parser.add_argument("--at", help="YYYY-MM-DDTHH:MM")
    parser.set_defaults(handler=handler)
    return parser


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "washout", help="boiler washout jobs and water treatment"
    )
    sub = cmd.add_subparsers(dest="washout_command", required=True)

    plan = sub.add_parser("plan", help="plan a washout job")
    plan.add_argument("locomotive")
    plan.add_argument("--for", dest="for_date", required=True, help="planned date")
    plan.add_argument("--by", required=True, help="planner person code")
    plan.add_argument("--lead", required=True, help="job lead person code")
    plan.add_argument("--reason")
    plan.add_argument("--notes")
    plan.add_argument("--at", help="YYYY-MM-DDTHH:MM")
    plan.set_defaults(handler=_plan)

    cancel = sub.add_parser("cancel", help="stand down a planned job")
    cancel.add_argument("job")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--at")
    cancel.set_defaults(handler=_cancel)

    _stage_parser(sub, "drain", "drain the boiler cold", _drain)
    _stage_parser(sub, "plugs", "remove plugs and mudhole doors", _plugs)
    _stage_parser(sub, "wash", "wash the boiler out", _wash)
    _stage_parser(sub, "inspect", "fitter's internal inspection", _inspect)
    _stage_parser(sub, "refill", "refit plugs and refill", _refill)
    _stage_parser(sub, "return", "return the engine to service", _return)

    finding = sub.add_parser("finding", help="record an inspection finding")
    finding.add_argument("job")
    finding.add_argument("--kind", choices=washouts.FINDING_KINDS, required=True)
    finding.add_argument("--severity", choices=washouts.SEVERITIES, required=True)
    finding.add_argument("--description", required=True)
    finding.add_argument("--by", required=True, help="person code")
    finding.add_argument("--scale-mm", help="scale thickness, scale kind only")
    finding.add_argument(
        "--raise-defect",
        action="store_true",
        help="also raise a maintenance defect (critical always does)",
    )
    finding.add_argument("--at")
    finding.set_defaults(handler=_finding)

    resolve = sub.add_parser("resolve-finding", help="resolve a finding")
    resolve.add_argument("finding")
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--by", required=True, help="person code")
    resolve.add_argument("--at")
    resolve.set_defaults(handler=_resolve_finding)

    steam_test = sub.add_parser("steam-test", help="raise steam and prove tight")
    steam_test.add_argument("job")
    steam_test.add_argument("--by", required=True, help="person code")
    steam_test.add_argument("--pressure-psi", type=int, required=True)
    steam_test.add_argument("--leaks", type=int, help="leaks found (fails test)")
    steam_test.add_argument("--at")
    steam_test.set_defaults(handler=_steam_test)

    water_test = sub.add_parser("water-test", help="record a boiler-water sample")
    water_test.add_argument("locomotive")
    water_test.add_argument("--by", required=True, help="person code")
    water_test.add_argument("--tds", type=int, required=True, help="ppm")
    water_test.add_argument("--ph", required=True, help="e.g. 10.5")
    water_test.add_argument("--hardness", type=int, required=True, help="mg/l as CaCO3")
    water_test.add_argument(
        "--sample-point", choices=washouts.SAMPLE_POINTS, default="boiler"
    )
    water_test.add_argument("--chemical", help="treatment chemical dosed")
    water_test.add_argument("--dose-kg", help="chemical dose in kg")
    water_test.add_argument("--job", help="washout job this test belongs to")
    water_test.add_argument("--notes")
    water_test.add_argument("--at")
    water_test.set_defaults(handler=_water_test)

    water_tests = sub.add_parser("water-tests", help="list boiler-water samples")
    water_tests.add_argument("--locomotive")
    water_tests.add_argument("--verdict", choices=washouts.VERDICTS)
    water_tests.add_argument("--on", help="tested date")
    water_tests.set_defaults(handler=_water_tests)

    cost = sub.add_parser("cost", help="record a job cost")
    cost.add_argument("job")
    cost.add_argument("--kind", choices=washouts.COST_KINDS, required=True)
    cost.add_argument("--amount", help="stated amount (other kind, or a check)")
    cost.add_argument("--labour-minutes", type=int)
    cost.add_argument("--rate", help="labour rate per hour")
    cost.add_argument("--chemical-kg")
    cost.add_argument("--price-kg", help="chemical price per kg")
    cost.add_argument("--water-litres", type=int)
    cost.add_argument("--price-kl", help="water price per kilolitre")
    cost.add_argument("--date", help="incurred date")
    cost.add_argument("--reference")
    cost.add_argument("--notes")
    cost.add_argument("--at")
    cost.set_defaults(handler=_cost)

    log = sub.add_parser("log", help="add a note to the job sheet")
    log.add_argument("job")
    log.add_argument("--summary", required=True)
    log.add_argument("--by", help="person code")
    log.add_argument("--at")
    log.set_defaults(handler=_log)

    listing = sub.add_parser("list", help="list washout jobs")
    listing.add_argument("--status", choices=tuple(washouts.JOB_STATUSES))
    listing.add_argument("--locomotive")
    listing.add_argument("--on", help="planned-for date")
    listing.add_argument("--at", help="as-of moment")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one job in full")
    show.add_argument("job")
    show.add_argument("--at", help="as-of moment")
    show.set_defaults(handler=_show)

    compliance = sub.add_parser("compliance", help="compliance check")
    compliance.add_argument("job")
    compliance.add_argument("--at", help="as-of moment")
    compliance.set_defaults(handler=_compliance)

    costs = sub.add_parser("costs", help="job cost summary")
    costs.add_argument("job")
    costs.add_argument("--at", help="as-of moment")
    costs.set_defaults(handler=_costs)

    due = sub.add_parser("due", help="fleet due list, or one locomotive")
    due.add_argument("--locomotive", help="answer for this locomotive only")
    due.add_argument("--on", help="as-of date")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="washout fleet summary")
    report.add_argument("--on", help="as-of date")
    report.set_defaults(handler=_report)
