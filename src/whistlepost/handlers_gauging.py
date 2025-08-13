"""CLI handlers for loading-gauge / structure-gauge clearances."""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import Any

from . import gauging
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return gauging.parse_moment(value) if value else None


def _points(values: list[str] | None, what: str) -> list[tuple[int, int]]:
    """Parse repeatable HEIGHT:WIDTH millimetre point arguments."""
    points: list[tuple[int, int]] = []
    for value in values or []:
        height, sep, width = value.partition(":")
        if not sep:
            raise ValidationError(
                f"invalid {what} point {value!r} (want HEIGHT:WIDTH mm)"
            )
        try:
            points.append((int(height), int(width)))
        except ValueError as exc:
            raise ValidationError(
                f"invalid {what} point {value!r} (want HEIGHT:WIDTH mm)"
            ) from exc
    return points


def _asset_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--locomotive", help="locomotive number")
    parser.add_argument("--vehicle", help="vehicle number")


def _profile_create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.create_profile(
        store,
        args.actor,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        measured_by_ref=args.by,
        sway_mm=args.sway_mm,
        bounce_mm=args.bounce_mm or 0,
        points=_points(args.point, "profile"),
        notes=args.notes or "",
        at=_at(args),
    )


def _profile_point(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.add_profile_point(
        store,
        args.actor,
        args.profile,
        height_mm=args.height_mm,
        half_width_mm=args.half_width_mm,
        at=_at(args),
    )


def _profile_point_remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.remove_profile_point(
        store, args.actor, args.profile, height_mm=args.height_mm, at=_at(args)
    )


def _profile_approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.approve_profile(
        store, args.actor, args.profile, approved_by_ref=args.by, at=_at(args)
    )


def _profile_withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.withdraw_profile(
        store, args.actor, args.profile, reason=args.reason, at=_at(args)
    )


def _profile_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = gauging.list_profiles(
        store,
        status=args.status,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
    )
    return {"profiles": rows, "count": len(rows)}


def _profile_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.show_profile(store, args.profile)


def _clearance_survey(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.survey_clearance(
        store,
        args.actor,
        kind=args.kind,
        name=args.name,
        milepost_m=args.milepost,
        side=args.side,
        surveyed_by_ref=args.by,
        points=_points(args.point, "clearance"),
        section_ref=args.section,
        station_ref=args.station,
        structure_ref=args.structure,
        soffit_height_mm=args.soffit_mm,
        resurvey_due_on=parse_date(args.resurvey_due) if args.resurvey_due else None,
        supersedes_ref=args.supersedes,
        notes=args.notes or "",
        at=_at(args),
    )


def _clearance_invalidate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.invalidate_clearance(
        store, args.actor, args.clearance, reason=args.reason, at=_at(args)
    )


def _clearance_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = gauging.list_clearances(
        store,
        status=args.status,
        kind=args.kind,
        section_ref=args.section,
        station_ref=args.station,
        overdue_only=args.overdue,
        on=optional_on(args),
    )
    return {"clearances": rows, "count": len(rows)}


def _clearance_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.show_clearance(store, args.clearance, on=optional_on(args))


def _track_work(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.record_track_work(
        store,
        args.actor,
        section_ref=args.section,
        kind=args.kind,
        description=args.description,
        by_ref=args.by,
        at=_at(args),
    )


def _assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.assess(
        store,
        args.actor,
        profile_ref=args.profile,
        section_ref=args.section,
        assessed_by_ref=args.by,
        notes=args.notes or "",
        at=_at(args),
    )


def _assessment_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = gauging.list_assessments(
        store,
        status=args.status,
        verdict=args.verdict,
        section_ref=args.section,
        profile_ref=args.profile,
    )
    return {"assessments": rows, "count": len(rows)}


def _assessment_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.show_assessment(store, args.assessment)


def _restriction_impose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.impose_restriction(
        store,
        args.actor,
        section_ref=args.section,
        kind=args.kind,
        reason=args.reason,
        imposed_by_ref=args.by,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        max_speed_kmh=args.max_speed,
        expires_on=parse_date(args.expires) if args.expires else None,
        at=_at(args),
    )


def _restriction_lift(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.lift_restriction(
        store,
        args.actor,
        args.restriction,
        reason=args.reason,
        lifted_by_ref=args.by,
        at=_at(args),
    )


def _restriction_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = gauging.list_restrictions(
        store,
        status=args.status,
        section_ref=args.section,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        on=optional_on(args),
    )
    return {"restrictions": rows, "count": len(rows)}


def _check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.clearance_for(
        store,
        section_ref=args.section,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        on=optional_on(args),
    )


def _route(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.route_clearance(
        store,
        from_station_ref=args.from_station,
        to_station_ref=args.to_station,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        on=optional_on(args),
    )


def _run_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.plan_run(
        store,
        args.actor,
        section_ref=args.section,
        planned_by_ref=args.by,
        lead_ref=args.lead,
        planned_for=parse_date(args.for_date),
        frame_half_width_mm=args.frame_half_width_mm,
        frame_height_mm=args.frame_height_mm,
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        profile_ref=args.profile,
        max_speed_kmh=args.max_speed,
        notes=args.notes or "",
        at=_at(args),
    )


def _run_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.cancel_run(
        store, args.actor, args.run, reason=args.reason, at=_at(args)
    )


def _run_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.start_run(store, args.actor, args.run, by_ref=args.by, at=_at(args))


def _run_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.complete_run(
        store,
        args.actor,
        args.run,
        by_ref=args.by,
        distance_m=args.distance_m,
        at=_at(args),
    )


def _run_abort(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.abort_run(
        store,
        args.actor,
        args.run,
        by_ref=args.by,
        reason=args.reason,
        distance_m=args.distance_m,
        at=_at(args),
    )


def _finding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.record_finding(
        store,
        args.actor,
        args.run,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        found_by_ref=args.by,
        clearance_ref=args.clearance,
        margin_mm=args.margin_mm,
        raise_defect=args.raise_defect,
        at=_at(args),
    )


def _resolve_finding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.resolve_finding(
        store,
        args.actor,
        args.finding,
        resolution=args.resolution,
        resolved_by_ref=args.by,
        at=_at(args),
    )


def _cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.record_cost(
        store,
        args.actor,
        args.run,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount) if args.amount else None,
        labour_minutes=args.labour_minutes,
        rate_cents_per_hour=parse_money_cents(args.rate) if args.rate else None,
        equipment_days=args.equipment_days,
        price_cents_per_day=(
            parse_money_cents(args.price_day) if args.price_day else None
        ),
        incurred_on=parse_date(args.date) if args.date else None,
        reference=args.reference or "",
        notes=args.notes or "",
        at=_at(args),
    )


def _log(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.log_note(
        store,
        args.actor,
        args.run,
        summary=args.summary,
        by_ref=args.by,
        at=_at(args),
    )


def _run_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = gauging.list_runs(
        store,
        status=args.status,
        section_ref=args.section,
        on=optional_on(args),
        now=_at(args),
    )
    return {"gauging_runs": rows, "count": len(rows)}


def _run_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.show_run(store, args.run, now=_at(args))


def _compliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.compliance(store, args.run, now=_at(args))


def _costs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.costs_summary(store, args.run, now=_at(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return gauging.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "gauging", help="loading-gauge and structure-gauge clearances"
    )
    sub = cmd.add_subparsers(dest="gauging_command", required=True)

    profile = sub.add_parser("profile", help="create a draft gauging profile")
    _asset_args(profile)
    profile.add_argument("--by", required=True, help="measurer person code")
    profile.add_argument("--sway-mm", type=int, required=True)
    profile.add_argument("--bounce-mm", type=int)
    profile.add_argument(
        "--point",
        action="append",
        help="HEIGHT:HALF_WIDTH mm, repeatable",
    )
    profile.add_argument("--notes")
    profile.add_argument("--at", help="YYYY-MM-DDTHH:MM")
    profile.set_defaults(handler=_profile_create)

    point = sub.add_parser("profile-point", help="add a point to a draft")
    point.add_argument("profile")
    point.add_argument("--height-mm", type=int, required=True)
    point.add_argument("--half-width-mm", type=int, required=True)
    point.add_argument("--at")
    point.set_defaults(handler=_profile_point)

    point_remove = sub.add_parser("profile-point-remove", help="remove a draft point")
    point_remove.add_argument("profile")
    point_remove.add_argument("--height-mm", type=int, required=True)
    point_remove.add_argument("--at")
    point_remove.set_defaults(handler=_profile_point_remove)

    approve = sub.add_parser("profile-approve", help="approve a draft profile")
    approve.add_argument("profile")
    approve.add_argument("--by", required=True, help="structures examiner code")
    approve.add_argument("--at")
    approve.set_defaults(handler=_profile_approve)

    withdraw = sub.add_parser("profile-withdraw", help="withdraw a profile")
    withdraw.add_argument("profile")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--at")
    withdraw.set_defaults(handler=_profile_withdraw)

    profiles = sub.add_parser("profiles", help="list gauging profiles")
    profiles.add_argument("--status", choices=tuple(gauging.PROFILE_STATUSES))
    _asset_args(profiles)
    profiles.set_defaults(handler=_profile_list)

    profile_show = sub.add_parser("profile-show", help="show one profile")
    profile_show.add_argument("profile")
    profile_show.set_defaults(handler=_profile_show)

    survey = sub.add_parser("survey", help="survey a lineside clearance")
    survey.add_argument("--kind", choices=gauging.CLEARANCE_KINDS, required=True)
    survey.add_argument("--name", required=True)
    survey.add_argument("--section")
    survey.add_argument("--station")
    survey.add_argument("--structure")
    survey.add_argument("--milepost", type=int, required=True, help="metres")
    survey.add_argument("--side", choices=gauging.SIDES, required=True)
    survey.add_argument("--soffit-mm", type=int)
    survey.add_argument(
        "--point", action="append", required=True, help="HEIGHT:CLEARANCE mm"
    )
    survey.add_argument("--by", required=True, help="surveyor person code")
    survey.add_argument("--resurvey-due", help="YYYY-MM-DD")
    survey.add_argument("--supersedes", help="clearance code this re-surveys")
    survey.add_argument("--notes")
    survey.add_argument("--at")
    survey.set_defaults(handler=_clearance_survey)

    invalidate = sub.add_parser("invalidate", help="strike a clearance survey off")
    invalidate.add_argument("clearance")
    invalidate.add_argument("--reason", required=True)
    invalidate.add_argument("--at")
    invalidate.set_defaults(handler=_clearance_invalidate)

    clearances = sub.add_parser("clearances", help="list clearance surveys")
    clearances.add_argument("--status", choices=gauging.CLEARANCE_STATUSES)
    clearances.add_argument("--kind", choices=gauging.CLEARANCE_KINDS)
    clearances.add_argument("--section")
    clearances.add_argument("--station")
    clearances.add_argument("--overdue", action="store_true")
    clearances.add_argument("--on", help="as-of date")
    clearances.set_defaults(handler=_clearance_list)

    clearance_show = sub.add_parser("clearance-show", help="show one clearance")
    clearance_show.add_argument("clearance")
    clearance_show.add_argument("--on")
    clearance_show.set_defaults(handler=_clearance_show)

    track_work = sub.add_parser(
        "track-work", help="record track work; surveys fall due"
    )
    track_work.add_argument("section")
    track_work.add_argument("--kind", choices=gauging.TRACK_WORK_KINDS, required=True)
    track_work.add_argument("--description", required=True)
    track_work.add_argument("--by", required=True, help="person code")
    track_work.add_argument("--at")
    track_work.set_defaults(handler=_track_work)

    assess = sub.add_parser("assess", help="assess a profile over a section")
    assess.add_argument("profile")
    assess.add_argument("section")
    assess.add_argument("--by", required=True, help="structures examiner code")
    assess.add_argument("--notes")
    assess.add_argument("--at")
    assess.set_defaults(handler=_assess)

    assessments = sub.add_parser("assessments", help="list assessments")
    assessments.add_argument("--status", choices=gauging.ASSESSMENT_STATUSES)
    assessments.add_argument("--verdict", choices=gauging.VERDICTS)
    assessments.add_argument("--section")
    assessments.add_argument("--profile")
    assessments.set_defaults(handler=_assessment_list)

    assessment_show = sub.add_parser("assessment-show", help="show one assessment")
    assessment_show.add_argument("assessment")
    assessment_show.set_defaults(handler=_assessment_show)

    restrict = sub.add_parser("restrict", help="impose a manual restriction")
    restrict.add_argument("section")
    _asset_args(restrict)
    restrict.add_argument("--kind", choices=gauging.RESTRICTION_KINDS, required=True)
    restrict.add_argument("--max-speed", type=int, help="km/h, speed kind")
    restrict.add_argument("--reason", required=True)
    restrict.add_argument("--by", required=True, help="structures examiner code")
    restrict.add_argument("--expires", help="YYYY-MM-DD")
    restrict.add_argument("--at")
    restrict.set_defaults(handler=_restriction_impose)

    lift = sub.add_parser("lift", help="lift a manual restriction")
    lift.add_argument("restriction")
    lift.add_argument("--reason", required=True)
    lift.add_argument("--by", required=True, help="structures examiner code")
    lift.add_argument("--at")
    lift.set_defaults(handler=_restriction_lift)

    restrictions = sub.add_parser("restrictions", help="list restrictions")
    restrictions.add_argument("--status", choices=("active", "lifted"))
    restrictions.add_argument("--section")
    _asset_args(restrictions)
    restrictions.add_argument("--on")
    restrictions.set_defaults(handler=_restriction_list)

    check = sub.add_parser("check", help="is an asset cleared over a section?")
    check.add_argument("section")
    _asset_args(check)
    check.add_argument("--on")
    check.set_defaults(handler=_check)

    route = sub.add_parser("route", help="clearance between two stations")
    route.add_argument("from_station")
    route.add_argument("to_station")
    _asset_args(route)
    route.add_argument("--on")
    route.set_defaults(handler=_route)

    plan = sub.add_parser("run-plan", help="plan a physical gauging run")
    plan.add_argument("section")
    _asset_args(plan)
    plan.add_argument("--profile", help="approved profile the frame proves")
    plan.add_argument("--for", dest="for_date", required=True)
    plan.add_argument("--by", required=True, help="planner person code")
    plan.add_argument("--lead", required=True, help="run lead person code")
    plan.add_argument("--frame-half-width-mm", type=int, required=True)
    plan.add_argument("--frame-height-mm", type=int, required=True)
    plan.add_argument("--max-speed", type=int, default=15, help="km/h")
    plan.add_argument("--notes")
    plan.add_argument("--at")
    plan.set_defaults(handler=_run_plan)

    cancel = sub.add_parser("run-cancel", help="stand a planned run down")
    cancel.add_argument("run")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--at")
    cancel.set_defaults(handler=_run_cancel)

    start = sub.add_parser("run-start", help="start the gauging run")
    start.add_argument("run")
    start.add_argument("--by", required=True, help="driver person code")
    start.add_argument("--at")
    start.set_defaults(handler=_run_start)

    complete = sub.add_parser("run-complete", help="complete the run")
    complete.add_argument("run")
    complete.add_argument("--by", required=True, help="person code")
    complete.add_argument("--distance-m", type=int, required=True)
    complete.add_argument("--at")
    complete.set_defaults(handler=_run_complete)

    abort = sub.add_parser("run-abort", help="abort a running frame")
    abort.add_argument("run")
    abort.add_argument("--by", required=True, help="person code")
    abort.add_argument("--reason", required=True)
    abort.add_argument("--distance-m", type=int)
    abort.add_argument("--at")
    abort.set_defaults(handler=_run_abort)

    finding = sub.add_parser("finding", help="record a run finding")
    finding.add_argument("run")
    finding.add_argument("--kind", choices=gauging.FINDING_KINDS, required=True)
    finding.add_argument("--severity", choices=gauging.SEVERITIES, required=True)
    finding.add_argument("--description", required=True)
    finding.add_argument("--by", required=True, help="person code")
    finding.add_argument("--clearance", help="clearance code struck/seen")
    finding.add_argument("--margin-mm", type=int)
    finding.add_argument("--raise-defect", action="store_true")
    finding.add_argument("--at")
    finding.set_defaults(handler=_finding)

    resolve = sub.add_parser("resolve-finding", help="resolve a finding")
    resolve.add_argument("finding")
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--by", required=True, help="person code")
    resolve.add_argument("--at")
    resolve.set_defaults(handler=_resolve_finding)

    cost = sub.add_parser("cost", help="record a run cost")
    cost.add_argument("run")
    cost.add_argument("--kind", choices=gauging.COST_KINDS, required=True)
    cost.add_argument("--amount", help="stated amount (other, or a check)")
    cost.add_argument("--labour-minutes", type=int)
    cost.add_argument("--rate", help="labour rate per hour")
    cost.add_argument("--equipment-days", type=int)
    cost.add_argument("--price-day", help="equipment price per day")
    cost.add_argument("--date", help="incurred date")
    cost.add_argument("--reference")
    cost.add_argument("--notes")
    cost.add_argument("--at")
    cost.set_defaults(handler=_cost)

    log = sub.add_parser("log", help="add a note to the run sheet")
    log.add_argument("run")
    log.add_argument("--summary", required=True)
    log.add_argument("--by", help="person code")
    log.add_argument("--at")
    log.set_defaults(handler=_log)

    runs = sub.add_parser("runs", help="list gauging runs")
    runs.add_argument("--status", choices=tuple(gauging.RUN_STATUSES))
    runs.add_argument("--section")
    runs.add_argument("--on", help="planned-for date")
    runs.add_argument("--at", help="as-of moment")
    runs.set_defaults(handler=_run_list)

    run_show = sub.add_parser("run-show", help="show one run in full")
    run_show.add_argument("run")
    run_show.add_argument("--at", help="as-of moment")
    run_show.set_defaults(handler=_run_show)

    compliance = sub.add_parser("compliance", help="run compliance check")
    compliance.add_argument("run")
    compliance.add_argument("--at", help="as-of moment")
    compliance.set_defaults(handler=_compliance)

    costs = sub.add_parser("costs", help="run cost summary")
    costs.add_argument("run")
    costs.add_argument("--at", help="as-of moment")
    costs.set_defaults(handler=_costs)

    due = sub.add_parser("due", help="surveys owed and stale verdicts")
    due.add_argument("--on", help="as-of date")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="gauging register summary")
    report.add_argument("--on", help="as-of date")
    report.set_defaults(handler=_report)
