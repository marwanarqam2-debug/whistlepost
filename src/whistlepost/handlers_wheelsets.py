"""CLI handlers for wheelsets and tyres.

Dimensions on the command line are millimetres with at most one
decimal place (``914.0``, ``22.5``) and are converted to integer
tenths here, at the edge, so the domain only ever sees integers.
Money goes through ``parse_money_cents`` as everywhere else.
"""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import wheelsets
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _tenths(text: str, what: str) -> int:
    """Millimetres (one decimal at most) to integer tenths."""
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid {what} in millimetres: {text!r}") from exc
    if not value.is_finite():
        raise ValidationError(f"invalid {what} in millimetres: {text!r}")
    tenths = value * 10
    if tenths != tenths.to_integral_value():
        raise ValidationError(f"{what} is finer than 0.1mm: {text!r}")
    return int(tenths)


def _opt_tenths(text: str | None, what: str) -> int | None:
    return _tenths(text, what) if text else None


def _money(text: str | None) -> int:
    return parse_money_cents(text) if text else 0


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.register_wheelset(
        store,
        args.actor,
        serial=args.serial,
        kind=args.kind,
        tyre_kind=args.tyre_kind or "tyred",
        nominal_diameter_tenths=_tenths(args.nominal_diameter, "nominal diameter"),
        min_diameter_tenths=_tenths(args.min_diameter, "minimum diameter"),
        current_diameter_tenths=_opt_tenths(args.current_diameter, "current diameter"),
        acquired_on=parse_date(args.acquired),
        manufacturer=args.manufacturer or "",
        built_year=args.built_year,
        location=args.location or "",
        flange_thickness_min_tenths=_opt_tenths(
            args.flange_min, "flange thickness minimum"
        )
        or 220,
        flange_height_max_tenths=_opt_tenths(args.flange_height_max, "flange height")
        or 360,
        tread_hollow_max_tenths=_opt_tenths(args.hollow_max, "tread hollow") or 50,
        back_to_back_min_tenths=_opt_tenths(args.back_min, "back-to-back minimum")
        or 13570,
        back_to_back_max_tenths=_opt_tenths(args.back_max, "back-to-back maximum")
        or 13650,
        diameter_diff_max_tenths=_opt_tenths(args.diff_max, "diameter difference")
        or 20,
        measurement_interval_days=args.measurement_days or 180,
        mileage_m=args.mileage_m or 0,
        purchase_cost_cents=_money(args.purchase_cost),
        recorded_by_ref=args.by,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_wheelsets(
        store,
        status=args.status,
        kind=args.kind,
        host_kind=args.host_kind,
        fit_only=args.fit,
        on=optional_on(args),
    )
    return {"wheelsets": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.show_wheelset(store, args.wheelset, on=optional_on(args))


def _location(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.set_location(
        store,
        args.actor,
        args.wheelset,
        location=args.location,
        by_ref=args.by,
        on=optional_on(args),
    )


def _limits(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.revise_limits(
        store,
        args.actor,
        args.wheelset,
        by_ref=args.by,
        reason=args.reason,
        flange_thickness_min_tenths=_opt_tenths(args.flange_min, "flange minimum"),
        flange_height_max_tenths=_opt_tenths(args.flange_height_max, "flange height"),
        tread_hollow_max_tenths=_opt_tenths(args.hollow_max, "tread hollow"),
        back_to_back_min_tenths=_opt_tenths(args.back_min, "back-to-back minimum"),
        back_to_back_max_tenths=_opt_tenths(args.back_max, "back-to-back maximum"),
        diameter_diff_max_tenths=_opt_tenths(args.diff_max, "diameter difference"),
        measurement_interval_days=args.measurement_days,
        on=optional_on(args),
    )


def _fit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.fit_wheelset(
        store,
        args.actor,
        args.wheelset,
        host_kind=args.host_kind,
        host_ref=args.host,
        position=args.position,
        by_ref=args.by,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.remove_wheelset(
        store,
        args.actor,
        args.wheelset,
        by_ref=args.by,
        reason=args.reason,
        mileage_m=args.mileage_m,
        on=optional_on(args),
    )


def _swap(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.swap_wheelset(
        store,
        args.actor,
        args.out_wheelset,
        args.in_wheelset,
        by_ref=args.by,
        reason=args.reason,
        mileage_m=args.mileage_m,
        cost_cents=_money(args.cost),
        on=optional_on(args),
        notes=args.notes or "",
    )


def _assignments(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_assignments(
        store,
        wheelset_ref=args.wheelset,
        host_kind=args.host_kind,
        host_ref=args.host,
        open_only=args.open,
    )
    return {"assignments": rows, "count": len(rows)}


def _host(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.host_wheelsets(
        store, args.host_kind, args.host, on=optional_on(args)
    )


def _measure(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.record_measurement(
        store,
        args.actor,
        args.wheelset,
        measured_by_ref=args.by,
        left_diameter_tenths=_tenths(args.left_diameter, "left diameter"),
        right_diameter_tenths=_tenths(args.right_diameter, "right diameter"),
        left_flange_thickness_tenths=_tenths(args.left_flange, "left flange thickness"),
        right_flange_thickness_tenths=_tenths(
            args.right_flange, "right flange thickness"
        ),
        left_flange_height_tenths=_tenths(
            args.left_flange_height, "left flange height"
        ),
        right_flange_height_tenths=_tenths(
            args.right_flange_height, "right flange height"
        ),
        left_tread_hollow_tenths=_tenths(args.left_hollow, "left tread hollow"),
        right_tread_hollow_tenths=_tenths(args.right_hollow, "right tread hollow"),
        back_to_back_tenths=_tenths(args.back_to_back, "back-to-back"),
        mileage_m=args.mileage_m,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _measurements(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_measurements(store, args.wheelset, verdict=args.verdict)
    return {"measurements": rows, "count": len(rows)}


def _wear(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.wear_rates(store, args.wheelset)


def _forecast(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.forecast(store, args.wheelset, on=optional_on(args))


def _turn_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.plan_turning(
        store,
        args.actor,
        args.wheelset,
        lathe=args.lathe,
        reason=args.reason,
        target_diameter_tenths=_tenths(args.target_diameter, "target diameter"),
        planned_by_ref=args.by,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _turn_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.start_turning(
        store, args.actor, args.turning, operator_ref=args.by, on=optional_on(args)
    )


def _turn_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.complete_turning(
        store,
        args.actor,
        args.turning,
        after_diameter_tenths=_tenths(args.after_diameter, "after diameter"),
        after_flange_thickness_tenths=_tenths(
            args.after_flange, "after flange thickness"
        ),
        after_flange_height_tenths=_tenths(
            args.after_flange_height, "after flange height"
        ),
        after_tread_hollow_tenths=_tenths(args.after_hollow, "after tread hollow"),
        after_back_to_back_tenths=_tenths(args.after_back, "after back-to-back"),
        cost_cents=_money(args.cost),
        on=optional_on(args),
        notes=args.notes or "",
    )


def _turn_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.cancel_turning(
        store,
        args.actor,
        args.turning,
        by_ref=args.by,
        reason=args.reason,
        on=optional_on(args),
    )


def _turnings(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_turnings(
        store, wheelset_ref=args.wheelset, status=args.status
    )
    return {"turnings": rows, "count": len(rows)}


def _axle_test(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.record_axle_test(
        store,
        args.actor,
        args.wheelset,
        method=args.method or "ultrasonic",
        tester_ref=args.by,
        result=args.result,
        defect_location=args.defect_location or "",
        defect_depth_tenths=_opt_tenths(args.defect_depth, "defect depth"),
        defect_length_tenths=_opt_tenths(args.defect_length, "defect length"),
        next_due_on=parse_date(args.next_due) if args.next_due else None,
        cost_cents=_money(args.cost),
        on=optional_on(args),
        notes=args.notes or "",
    )


def _axle_tests(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_axle_tests(
        store, wheelset_ref=args.wheelset, result=args.result
    )
    return {"axle_tests": rows, "count": len(rows)}


def _bearing(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.record_bearing_exam(
        store,
        args.actor,
        args.wheelset,
        bearing_kind=args.bearing_kind or "plain",
        side=args.side or "both",
        examiner_ref=args.by,
        clearance_tenths=_tenths(args.clearance, "bearing clearance"),
        clearance_limit_tenths=_tenths(args.clearance_limit, "clearance limit"),
        result=args.result,
        lubricant=args.lubricant or "",
        next_due_on=parse_date(args.next_due) if args.next_due else None,
        cost_cents=_money(args.cost),
        on=optional_on(args),
        notes=args.notes or "",
    )


def _bearings(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_bearing_exams(
        store, wheelset_ref=args.wheelset, result=args.result
    )
    return {"bearing_exams": rows, "count": len(rows)}


def _restrict(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.restrict_wheelset(
        store,
        args.actor,
        args.wheelset,
        kind=args.kind,
        reason=args.reason,
        by_ref=args.by,
        max_speed_kmh=args.max_speed,
        on=optional_on(args),
    )


def _clear_restriction(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.clear_restriction(
        store,
        args.actor,
        args.restriction,
        by_ref=args.by,
        clearance=args.clearance,
        on=optional_on(args),
    )


def _restrictions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_restrictions(
        store, wheelset_ref=args.wheelset, open_only=args.open, kind=args.kind
    )
    return {"restrictions": rows, "count": len(rows)}


def _mileage(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.record_mileage(
        store,
        args.actor,
        args.wheelset,
        delta_m=args.delta_m,
        by_ref=args.by,
        source=args.source or "",
        on=optional_on(args),
        notes=args.notes or "",
    )


def _add_cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.add_cost(
        store,
        args.actor,
        args.wheelset,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount),
        by_ref=args.by,
        description=args.description or "",
        on=optional_on(args),
    )


def _costs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_costs(store, args.wheelset, kind=args.kind)
    return {"costs": rows, "count": len(rows)}


def _condemn(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.condemn_wheelset(
        store,
        args.actor,
        args.wheelset,
        reason=args.reason,
        authorised_by_ref=args.authorised_by,
        witness_ref=args.witness,
        on=optional_on(args),
        notes=args.notes or "",
    )


def _dispose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.dispose_wheelset(
        store,
        args.actor,
        args.condemnation,
        method=args.method,
        disposed_by_ref=args.by,
        witness_ref=args.witness,
        certificate_ref=args.certificate,
        proceeds_cents=_money(args.proceeds),
        on=optional_on(args),
    )


def _condemnations(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = wheelsets.list_condemnations(store, status=args.status)
    return {"condemnations": rows, "count": len(rows)}


def _history(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.history(store, args.wheelset, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.due_list(
        store,
        within_days=args.within_days if args.within_days is not None else 90,
        on=optional_on(args),
    )


def _at_risk(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.at_risk(
        store,
        within_days=args.within_days if args.within_days is not None else 180,
        on=optional_on(args),
    )


def _spare_cover(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.spare_cover(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return wheelsets.report(store, on=optional_on(args))


def _on_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--on", help="YYYY-MM-DD")


def _by_arg(parser: argparse.ArgumentParser, help_text: str = "fitter code") -> None:
    parser.add_argument("--by", required=True, help=help_text)


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "wheelset", help="wheelsets, tyres, lathe turnings and axle tests"
    )
    sub = cmd.add_subparsers(dest="wheelset_command", required=True)

    add = sub.add_parser("add", help="register a wheelset with its limits")
    add.add_argument("serial")
    add.add_argument("--kind", required=True, choices=wheelsets.WHEELSET_KINDS)
    add.add_argument("--tyre-kind", choices=wheelsets.TYRE_KINDS)
    add.add_argument("--nominal-diameter", required=True, help="mm, e.g. 914.0")
    add.add_argument("--min-diameter", required=True, help="mm")
    add.add_argument("--current-diameter", help="mm")
    add.add_argument("--acquired", required=True, help="YYYY-MM-DD")
    add.add_argument("--manufacturer")
    add.add_argument("--built-year", type=int)
    add.add_argument("--location")
    add.add_argument("--flange-min", help="mm")
    add.add_argument("--flange-height-max", help="mm")
    add.add_argument("--hollow-max", help="mm")
    add.add_argument("--back-min", help="mm")
    add.add_argument("--back-max", help="mm")
    add.add_argument("--diff-max", help="mm")
    add.add_argument("--measurement-days", type=int)
    add.add_argument("--mileage-m", type=int)
    add.add_argument("--purchase-cost", help="USD, e.g. 4200.00")
    add.add_argument("--by", help="recording fitter code")
    add.add_argument("--notes")
    _on_arg(add)
    add.set_defaults(handler=_add)

    listing = sub.add_parser("list", help="list wheelsets")
    listing.add_argument("--status", choices=tuple(wheelsets.WHEELSET_STATUSES))
    listing.add_argument("--kind", choices=wheelsets.WHEELSET_KINDS)
    listing.add_argument("--host-kind", choices=wheelsets.HOST_KINDS)
    listing.add_argument("--fit", action="store_true")
    _on_arg(listing)
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one wheelset in full")
    show.add_argument("wheelset")
    _on_arg(show)
    show.set_defaults(handler=_show)

    location = sub.add_parser("location", help="move a spare set's location")
    location.add_argument("wheelset")
    location.add_argument("location")
    _by_arg(location)
    _on_arg(location)
    location.set_defaults(handler=_location)

    limits = sub.add_parser("limits", help="revise condemning limits")
    limits.add_argument("wheelset")
    limits.add_argument("--reason", required=True)
    limits.add_argument("--flange-min", help="mm")
    limits.add_argument("--flange-height-max", help="mm")
    limits.add_argument("--hollow-max", help="mm")
    limits.add_argument("--back-min", help="mm")
    limits.add_argument("--back-max", help="mm")
    limits.add_argument("--diff-max", help="mm")
    limits.add_argument("--measurement-days", type=int)
    _by_arg(limits)
    _on_arg(limits)
    limits.set_defaults(handler=_limits)

    fit = sub.add_parser("fit", help="fit a spare wheelset under a vehicle")
    fit.add_argument("wheelset")
    fit.add_argument("--host-kind", required=True, choices=wheelsets.HOST_KINDS)
    fit.add_argument("--host", required=True, help="locomotive/vehicle number")
    fit.add_argument("--position", required=True, help="e.g. leading, bogie1-front")
    _by_arg(fit)
    fit.add_argument("--notes")
    _on_arg(fit)
    fit.set_defaults(handler=_fit)

    remove = sub.add_parser("remove", help="remove a fitted wheelset")
    remove.add_argument("wheelset")
    remove.add_argument("--reason", required=True)
    remove.add_argument("--mileage-m", type=int, help="odometer at removal")
    _by_arg(remove)
    _on_arg(remove)
    remove.set_defaults(handler=_remove)

    swap = sub.add_parser("swap", help="swap a fitted set for a spare set")
    swap.add_argument("out_wheelset")
    swap.add_argument("in_wheelset")
    swap.add_argument("--reason", required=True)
    swap.add_argument("--mileage-m", type=int)
    swap.add_argument("--cost", help="USD")
    _by_arg(swap)
    swap.add_argument("--notes")
    _on_arg(swap)
    swap.set_defaults(handler=_swap)

    assignments = sub.add_parser("assignments", help="the assignment ledger")
    assignments.add_argument("--wheelset")
    assignments.add_argument("--host-kind", choices=wheelsets.HOST_KINDS)
    assignments.add_argument("--host")
    assignments.add_argument("--open", action="store_true")
    assignments.set_defaults(handler=_assignments)

    host = sub.add_parser("host", help="wheelsets under one vehicle")
    host.add_argument("host_kind", choices=wheelsets.HOST_KINDS)
    host.add_argument("host")
    _on_arg(host)
    host.set_defaults(handler=_host)

    measure = sub.add_parser("measure", help="record a profile measurement")
    measure.add_argument("wheelset")
    for flag, help_text in (
        ("--left-diameter", "mm"),
        ("--right-diameter", "mm"),
        ("--left-flange", "flange thickness mm"),
        ("--right-flange", "flange thickness mm"),
        ("--left-flange-height", "mm"),
        ("--right-flange-height", "mm"),
        ("--left-hollow", "tread hollow mm"),
        ("--right-hollow", "tread hollow mm"),
        ("--back-to-back", "mm"),
    ):
        measure.add_argument(flag, required=True, help=help_text)
    measure.add_argument("--mileage-m", type=int)
    _by_arg(measure)
    measure.add_argument("--notes")
    _on_arg(measure)
    measure.set_defaults(handler=_measure)

    measurements = sub.add_parser("measurements", help="measurement history")
    measurements.add_argument("wheelset")
    measurements.add_argument("--verdict", choices=wheelsets.VERDICTS)
    measurements.set_defaults(handler=_measurements)

    for name, handler, help_text in (
        ("wear", _wear, "observed wear rates"),
        ("forecast", _forecast, "remaining life forecast"),
        ("history", _history, "one wheelset's whole life"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("wheelset")
        _on_arg(parser)
        parser.set_defaults(handler=handler)

    turn_plan = sub.add_parser("turn-plan", help="plan a lathe turning")
    turn_plan.add_argument("wheelset")
    turn_plan.add_argument("--lathe", required=True)
    turn_plan.add_argument("--reason", required=True)
    turn_plan.add_argument("--target-diameter", required=True, help="mm")
    _by_arg(turn_plan)
    turn_plan.add_argument("--notes")
    _on_arg(turn_plan)
    turn_plan.set_defaults(handler=_turn_plan)

    turn_start = sub.add_parser("turn-start", help="put a set on the lathe")
    turn_start.add_argument("turning")
    _by_arg(turn_start, "operator fitter code")
    _on_arg(turn_start)
    turn_start.set_defaults(handler=_turn_start)

    turn_complete = sub.add_parser(
        "turn-complete", help="complete a turning with its restored profile"
    )
    turn_complete.add_argument("turning")
    turn_complete.add_argument("--after-diameter", required=True, help="mm")
    turn_complete.add_argument("--after-flange", required=True, help="mm")
    turn_complete.add_argument("--after-flange-height", required=True, help="mm")
    turn_complete.add_argument("--after-hollow", required=True, help="mm")
    turn_complete.add_argument("--after-back", required=True, help="mm")
    turn_complete.add_argument("--cost", help="USD")
    turn_complete.add_argument("--notes")
    _on_arg(turn_complete)
    turn_complete.set_defaults(handler=_turn_complete)

    turn_cancel = sub.add_parser("turn-cancel", help="cancel a turning")
    turn_cancel.add_argument("turning")
    turn_cancel.add_argument("--reason", required=True)
    _by_arg(turn_cancel)
    _on_arg(turn_cancel)
    turn_cancel.set_defaults(handler=_turn_cancel)

    turnings = sub.add_parser("turnings", help="lathe turning history")
    turnings.add_argument("--wheelset")
    turnings.add_argument("--status", choices=tuple(wheelsets.TURNING_STATUSES))
    turnings.set_defaults(handler=_turnings)

    axle = sub.add_parser("axle-test", help="record an axle test")
    axle.add_argument("wheelset")
    axle.add_argument("--method", choices=wheelsets.AXLE_METHODS)
    axle.add_argument("--result", required=True, choices=wheelsets.AXLE_RESULTS)
    axle.add_argument("--defect-location")
    axle.add_argument("--defect-depth", help="mm")
    axle.add_argument("--defect-length", help="mm")
    axle.add_argument("--next-due", help="YYYY-MM-DD")
    axle.add_argument("--cost", help="USD")
    _by_arg(axle, "tester fitter code")
    axle.add_argument("--notes")
    _on_arg(axle)
    axle.set_defaults(handler=_axle_test)

    axle_tests = sub.add_parser("axle-tests", help="axle test history")
    axle_tests.add_argument("--wheelset")
    axle_tests.add_argument("--result", choices=wheelsets.AXLE_RESULTS)
    axle_tests.set_defaults(handler=_axle_tests)

    bearing = sub.add_parser("bearing", help="record a bearing/axlebox exam")
    bearing.add_argument("wheelset")
    bearing.add_argument("--bearing-kind", choices=wheelsets.BEARING_KINDS)
    bearing.add_argument("--side", choices=wheelsets.BEARING_SIDES)
    bearing.add_argument("--clearance", required=True, help="mm")
    bearing.add_argument("--clearance-limit", required=True, help="mm")
    bearing.add_argument("--result", required=True, choices=wheelsets.BEARING_RESULTS)
    bearing.add_argument("--lubricant")
    bearing.add_argument("--next-due", help="YYYY-MM-DD")
    bearing.add_argument("--cost", help="USD")
    _by_arg(bearing, "examiner fitter code")
    bearing.add_argument("--notes")
    _on_arg(bearing)
    bearing.set_defaults(handler=_bearing)

    bearings = sub.add_parser("bearings", help="bearing exam history")
    bearings.add_argument("--wheelset")
    bearings.add_argument("--result", choices=wheelsets.BEARING_RESULTS)
    bearings.set_defaults(handler=_bearings)

    restrict = sub.add_parser("restrict", help="raise a manual restriction")
    restrict.add_argument("wheelset")
    restrict.add_argument("--kind", required=True, choices=wheelsets.RESTRICTION_KINDS)
    restrict.add_argument("--reason", required=True)
    restrict.add_argument("--max-speed", type=int)
    _by_arg(restrict)
    _on_arg(restrict)
    restrict.set_defaults(handler=_restrict)

    clear = sub.add_parser("clear-restriction", help="clear a manual restriction")
    clear.add_argument("restriction")
    clear.add_argument("--clearance", required=True)
    _by_arg(clear)
    _on_arg(clear)
    clear.set_defaults(handler=_clear_restriction)

    restrictions = sub.add_parser("restrictions", help="restriction book")
    restrictions.add_argument("--wheelset")
    restrictions.add_argument("--open", action="store_true")
    restrictions.add_argument("--kind", choices=wheelsets.RESTRICTION_KINDS)
    restrictions.set_defaults(handler=_restrictions)

    mileage = sub.add_parser("mileage", help="add run mileage to a fitted set")
    mileage.add_argument("wheelset")
    mileage.add_argument("--delta-m", type=int, required=True)
    mileage.add_argument("--source")
    _by_arg(mileage)
    mileage.add_argument("--notes")
    _on_arg(mileage)
    mileage.set_defaults(handler=_mileage)

    add_cost = sub.add_parser("add-cost", help="post a manual cost")
    add_cost.add_argument("wheelset")
    add_cost.add_argument("--kind", required=True, choices=wheelsets.COST_KINDS)
    add_cost.add_argument("--amount", required=True, help="USD")
    add_cost.add_argument("--description")
    _by_arg(add_cost)
    _on_arg(add_cost)
    add_cost.set_defaults(handler=_add_cost)

    costs = sub.add_parser("costs", help="cost ledger for one wheelset")
    costs.add_argument("wheelset")
    costs.add_argument("--kind", choices=wheelsets.COST_KINDS)
    costs.set_defaults(handler=_costs)

    condemn = sub.add_parser("condemn", help="condemn a wheelset under witness")
    condemn.add_argument("wheelset")
    condemn.add_argument("--reason", required=True)
    condemn.add_argument("--authorised-by", required=True, help="station master")
    condemn.add_argument("--witness", required=True)
    condemn.add_argument("--notes")
    _on_arg(condemn)
    condemn.set_defaults(handler=_condemn)

    dispose = sub.add_parser("dispose", help="dispose of a condemned wheelset")
    dispose.add_argument("condemnation")
    dispose.add_argument("--method", required=True, choices=wheelsets.DISPOSAL_METHODS)
    dispose.add_argument("--certificate", required=True)
    dispose.add_argument("--proceeds", help="USD")
    dispose.add_argument("--witness", required=True)
    _by_arg(dispose)
    _on_arg(dispose)
    dispose.set_defaults(handler=_dispose)

    condemnations = sub.add_parser("condemnations", help="condemnation book")
    condemnations.add_argument("--status", choices=("condemned", "disposed"))
    condemnations.set_defaults(handler=_condemnations)

    for name, handler, help_text in (
        ("due", _due, "measurements/tests/exams falling due"),
        ("at-risk", _at_risk, "fleet at risk"),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("--within-days", type=int)
        _on_arg(parser)
        parser.set_defaults(handler=handler)

    for name, handler, help_text in (
        ("spare-cover", _spare_cover, "fit spares against the fitted fleet"),
        ("report", _report, "the whole wheelset book"),
    ):
        parser = sub.add_parser(name, help=help_text)
        _on_arg(parser)
        parser.set_defaults(handler=handler)
