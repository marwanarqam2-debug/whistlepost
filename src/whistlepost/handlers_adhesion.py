"""CLI handlers for low-adhesion / leaf-fall management."""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import Any

from . import adhesion
from .handler_helpers import optional_on
from .store import Store
from .values import parse_money_cents


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return adhesion.parse_moment(value) if value else None


def _moment_arg(value: str | None) -> datetime | None:
    return adhesion.parse_moment(value) if value else None


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.report_adhesion(
        store,
        args.actor,
        section_ref=args.section,
        condition=args.condition,
        severity=args.severity,
        effect=args.effect,
        service_ref=args.service,
        reported_by_ref=args.reported_by,
        chainage_m=args.chainage,
        overrun_m=args.overrun or 0,
        description=args.description or "",
        at=_at(args),
    )


def _assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.assess(
        store,
        args.actor,
        args.report,
        assessed_by_ref=args.by,
        restriction_required=not args.no_restriction,
        recommended_max_kmh=args.recommended_max,
        notes=args.notes or "",
        at=_at(args),
    )


def _restrict(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.impose_restriction(
        store,
        args.actor,
        args.report,
        imposed_by_ref=args.by,
        max_speed_kmh=args.max_speed,
        valid_minutes=args.valid_minutes,
        valid_from=_moment_arg(args.valid_from),
        supersede=args.supersede,
        notes=args.notes or "",
        at=_at(args),
    )


def _sander_check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.record_sander_check(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        checked_by_ref=args.by,
        sand_level_pct_before=args.level_before,
        nozzle_test="fail" if args.nozzle_failed else "pass",
        refilled_kg=args.refilled_kg or 0,
        sand_level_pct_after=args.level_after,
        notes=args.notes or "",
        at=_at(args),
    )


def _sander_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.sander_status(store, args.locomotive, now=_at(args))


def _sander_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = adhesion.list_sander_checks(
        store, locomotive_ref=args.locomotive, result=args.result
    )
    return {"sander_checks": rows, "count": len(rows)}


def _plan_treatment(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.plan_treatment(
        store,
        args.actor,
        args.report,
        locomotive_ref=args.locomotive,
        driver_ref=args.driver,
        planned_at=adhesion.parse_moment(args.planned_at),
        fireman_ref=args.fireman,
        gel_rate_ml_per_100m=(
            args.gel_rate
            if args.gel_rate is not None
            else adhesion.DEFAULT_GEL_RATE_ML_PER_100M
        ),
        gel_price_cents_per_litre=(
            parse_money_cents(args.gel_price)
            if args.gel_price
            else adhesion.DEFAULT_GEL_PRICE_CENTS_PER_LITRE
        ),
        loco_rate_cents_per_hour=(
            parse_money_cents(args.loco_rate)
            if args.loco_rate
            else adhesion.DEFAULT_LOCO_RATE_CENTS_PER_HOUR
        ),
        notes=args.notes or "",
        at=_at(args),
    )


def _complete_treatment(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.complete_treatment(
        store,
        args.actor,
        args.treatment,
        duration_minutes=args.duration,
        gel_used_ml=args.gel_used_ml,
        notes=args.notes or "",
        at=_at(args),
    )


def _cancel_treatment(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.cancel_treatment(
        store, args.actor, args.treatment, reason=args.reason, at=_at(args)
    )


def _retest(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.record_retest(
        store,
        args.actor,
        args.report,
        checked_by_ref=args.by,
        passed=not args.failed,
        kind=args.kind,
        notes=args.notes or "",
        at=_at(args),
    )


def _delay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.record_delay(
        store,
        args.actor,
        section_ref=args.section,
        service_ref=args.service,
        delay_minutes=args.minutes,
        cause=args.cause,
        report_ref=args.report,
        recorded_by_ref=args.by,
        notes=args.notes or "",
        at=_at(args),
    )


def _close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.close_report(store, args.actor, args.report, at=_at(args))


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.cancel_report(
        store, args.actor, args.report, reason=args.reason, at=_at(args)
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = adhesion.list_reports(
        store,
        status=args.status,
        condition=args.condition,
        severity=args.severity,
        section_ref=args.section,
        on=optional_on(args),
        now=_at(args),
    )
    return {"adhesion_reports": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.show_report(store, args.report, now=_at(args))


def _restrictions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    if args.in_force:
        return adhesion.restrictions_in_force(store, _at(args))
    rows = adhesion.list_restrictions(
        store,
        section_ref=args.section,
        status=args.status,
        in_force_at=_moment_arg(args.in_force_at),
        now=_at(args),
    )
    return {"restrictions": rows, "count": len(rows)}


def _treatments(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = adhesion.list_treatments(
        store, status=args.status, locomotive_ref=args.locomotive
    )
    return {"treatments": rows, "count": len(rows)}


def _delays(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.delay_summary(store, season=args.season)


def _compliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.compliance(store, args.report, now=_at(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.due_list(store, now=_at(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return adhesion.report(store, now=_at(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("adhesion", help="low-adhesion / leaf-fall management")
    sub = cmd.add_subparsers(dest="adhesion_command", required=True)

    add = sub.add_parser("add", help="report poor adhesion on a section")
    add.add_argument("section", help="section code")
    add.add_argument("--condition", choices=adhesion.CONDITIONS, required=True)
    add.add_argument("--severity", choices=adhesion.SEVERITIES, required=True)
    add.add_argument("--effect", choices=adhesion.EFFECTS, default="none")
    add.add_argument("--service", help="service that found it")
    add.add_argument("--reported-by", help="person code")
    add.add_argument("--chainage", type=int, help="metres into the section")
    add.add_argument("--overrun", type=int, help="slide overrun metres")
    add.add_argument("--description")
    add.add_argument("--at", help="YYYY-MM-DDTHH:MM")
    add.set_defaults(handler=_add)

    assess = sub.add_parser("assess", help="assess a report")
    assess.add_argument("report")
    assess.add_argument("--by", required=True, help="station master or signalman")
    assess.add_argument(
        "--no-restriction",
        action="store_true",
        help="no speed restriction needed",
    )
    assess.add_argument("--recommended-max", type=int, help="recommended ceiling km/h")
    assess.add_argument("--notes")
    assess.add_argument("--at")
    assess.set_defaults(handler=_assess)

    restrict = sub.add_parser(
        "restrict", help="impose/renew a temporary speed restriction"
    )
    restrict.add_argument("report")
    restrict.add_argument("--by", required=True)
    restrict.add_argument("--max-speed", type=int, required=True, help="km/h")
    restrict.add_argument("--valid-minutes", type=int, default=12 * 60)
    restrict.add_argument("--valid-from", help="YYYY-MM-DDTHH:MM")
    restrict.add_argument(
        "--supersede",
        action="store_true",
        help="replace any overlapping live restriction",
    )
    restrict.add_argument("--notes")
    restrict.add_argument("--at")
    restrict.set_defaults(handler=_restrict)

    sander = sub.add_parser("sander-check", help="record a sander check")
    sander.add_argument("locomotive")
    sander.add_argument("--by", required=True, help="fitter, driver or SM")
    sander.add_argument("--level-before", type=int, required=True, help="percent")
    sander.add_argument("--level-after", type=int, help="percent after refill")
    sander.add_argument("--refilled-kg", type=int)
    sander.add_argument("--nozzle-failed", action="store_true")
    sander.add_argument("--notes")
    sander.add_argument("--at")
    sander.set_defaults(handler=_sander_check)

    sander_status = sub.add_parser(
        "sander-status", help="may this engine's sanders be trusted"
    )
    sander_status.add_argument("locomotive")
    sander_status.add_argument("--at", help="as-of moment")
    sander_status.set_defaults(handler=_sander_status)

    sander_list = sub.add_parser("sander-list", help="list sander checks")
    sander_list.add_argument("--locomotive")
    sander_list.add_argument("--result", choices=("passed", "failed"))
    sander_list.set_defaults(handler=_sander_list)

    plan = sub.add_parser("plan-treatment", help="plan a treatment run")
    plan.add_argument("report")
    plan.add_argument("--locomotive", required=True)
    plan.add_argument("--driver", required=True)
    plan.add_argument("--fireman", help="required for steam")
    plan.add_argument("--planned-at", required=True, help="YYYY-MM-DDTHH:MM")
    plan.add_argument("--gel-rate", type=int, help="ml per 100m (default 250)")
    plan.add_argument("--gel-price", help="per litre, e.g. 4.50")
    plan.add_argument("--loco-rate", help="per hour, e.g. 85.00")
    plan.add_argument("--notes")
    plan.add_argument("--at")
    plan.set_defaults(handler=_plan_treatment)

    complete = sub.add_parser(
        "complete-treatment", help="complete and cost a treatment run"
    )
    complete.add_argument("treatment")
    complete.add_argument("--duration", type=int, required=True, help="minutes")
    complete.add_argument("--gel-used-ml", type=int)
    complete.add_argument("--notes")
    complete.add_argument("--at")
    complete.set_defaults(handler=_complete_treatment)

    cancel_treatment = sub.add_parser(
        "cancel-treatment", help="stand a planned run down"
    )
    cancel_treatment.add_argument("treatment")
    cancel_treatment.add_argument("--reason", required=True)
    cancel_treatment.add_argument("--at")
    cancel_treatment.set_defaults(handler=_cancel_treatment)

    retest = sub.add_parser("retest", help="retest/inspect and maybe clear")
    retest.add_argument("report")
    retest.add_argument("--by", required=True)
    retest.add_argument("--kind", choices=adhesion.RETEST_KINDS, default="retest_run")
    retest.add_argument("--failed", action="store_true")
    retest.add_argument("--notes")
    retest.add_argument("--at")
    retest.set_defaults(handler=_retest)

    delay = sub.add_parser("delay", help="attribute adhesion delay")
    delay.add_argument("section")
    delay.add_argument("service")
    delay.add_argument("--minutes", type=int, required=True)
    delay.add_argument("--cause", choices=adhesion.DELAY_CAUSES, required=True)
    delay.add_argument("--report")
    delay.add_argument("--by")
    delay.add_argument("--notes")
    delay.add_argument("--at")
    delay.set_defaults(handler=_delay)

    close = sub.add_parser("close", help="close a cleared report")
    close.add_argument("report")
    close.add_argument("--at")
    close.set_defaults(handler=_close)

    cancel = sub.add_parser("cancel", help="stand a report down")
    cancel.add_argument("report")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--at")
    cancel.set_defaults(handler=_cancel)

    listing = sub.add_parser("list", help="list adhesion reports")
    listing.add_argument("--status", choices=tuple(adhesion.REPORT_STATUSES))
    listing.add_argument("--condition", choices=adhesion.CONDITIONS)
    listing.add_argument("--severity", choices=adhesion.SEVERITIES)
    listing.add_argument("--section")
    listing.add_argument("--on", help="reported date")
    listing.add_argument("--at", help="as-of moment")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one report in full")
    show.add_argument("report")
    show.add_argument("--at", help="as-of moment")
    show.set_defaults(handler=_show)

    restrictions = sub.add_parser("restrictions", help="list restrictions")
    restrictions.add_argument("--section")
    restrictions.add_argument("--status", choices=adhesion.RESTRICTION_STATUSES)
    restrictions.add_argument(
        "--in-force",
        action="store_true",
        help="only those in force at --at (default now)",
    )
    restrictions.add_argument("--in-force-at", help="YYYY-MM-DDTHH:MM")
    restrictions.add_argument("--at", help="as-of moment")
    restrictions.set_defaults(handler=_restrictions)

    treatments = sub.add_parser("treatments", help="list treatment runs")
    treatments.add_argument("--status", choices=tuple(adhesion.TREATMENT_STATUSES))
    treatments.add_argument("--locomotive")
    treatments.set_defaults(handler=_treatments)

    delays = sub.add_parser("delays", help="delay totals and worst section")
    delays.add_argument("--season", choices=adhesion.SEASONS)
    delays.set_defaults(handler=_delays)

    compliance = sub.add_parser("compliance", help="compliance check")
    compliance.add_argument("report")
    compliance.add_argument("--at", help="as-of moment")
    compliance.set_defaults(handler=_compliance)

    due = sub.add_parser("due", help="assessment, treatment, sander due")
    due.add_argument("--at", help="as-of moment")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="adhesion totals digest")
    report.add_argument("--at", help="as-of moment")
    report.set_defaults(handler=_report)
