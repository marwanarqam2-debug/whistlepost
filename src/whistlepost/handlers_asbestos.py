"""CLI handlers for the asbestos register and management."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import asbestos
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _extent_hundredths(text: str) -> int:
    """Parse an extent like ``12.5`` into integer hundredths."""
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid extent: {text!r}") from exc
    if not value.is_finite():
        raise ValidationError(f"invalid extent: {text!r}")
    hundredths = value * 100
    if hundredths != hundredths.to_integral_value():
        raise ValidationError(f"extent is finer than 0.01: {text!r}")
    return int(hundredths)


def _scoring(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.scoring_table()


def _survey_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.commission_survey(
        store,
        args.actor,
        kind=args.kind,
        location_kind=args.location_kind,
        ref=args.ref,
        label=args.label or "",
        surveyor=args.surveyor,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _survey_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.start_survey(store, args.actor, args.survey, on=optional_on(args))


def _survey_report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.report_survey(
        store,
        args.actor,
        args.survey,
        report_ref=args.report_ref,
        on=optional_on(args),
    )


def _survey_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.close_survey(store, args.actor, args.survey, on=optional_on(args))


def _survey_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.cancel_survey(
        store, args.actor, args.survey, reason=args.reason, on=optional_on(args)
    )


def _survey_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = asbestos.list_surveys(
        store,
        status=args.status,
        kind=args.kind,
        location_kind=args.location_kind,
        on=optional_on(args),
    )
    return {"surveys": rows, "count": len(rows)}


def _survey_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.show_survey(store, args.survey, on=optional_on(args))


def _material_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.add_material(
        store,
        args.actor,
        args.survey,
        product_kind=args.product,
        fibre_kind=args.fibre,
        identification=args.identification or "presumed",
        location_detail=args.detail,
        extent_hundredths=_extent_hundredths(args.extent),
        extent_unit=args.unit,
        condition=args.condition,
        surface_treatment=args.surface,
        accessibility=args.accessibility or "accessible",
        occupancy=args.occupancy,
        activity=args.activity,
        exposure=args.exposure,
        maintenance=args.maintenance,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _material_assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.assess_material(
        store,
        args.actor,
        args.material,
        occupancy=args.occupancy,
        activity=args.activity,
        exposure=args.exposure,
        maintenance=args.maintenance,
        on=optional_on(args),
    )


def _material_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = asbestos.list_materials(
        store,
        status=args.status,
        risk_band_filter=args.risk_band,
        identification=args.identification,
        location_kind=args.location_kind,
        overdue_only=bool(args.overdue_only),
        on=optional_on(args),
    )
    return {"materials": rows, "count": len(rows)}


def _material_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.show_material(store, args.material, on=optional_on(args))


def _sample_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.record_sample(
        store,
        args.actor,
        args.material,
        sampler=args.sampler,
        lab_ref=args.lab_ref,
        result=args.result,
        sampled_on=parse_date(args.sampled_on) if args.sampled_on else None,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _material_downgrade(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.downgrade_material(
        store,
        args.actor,
        args.material,
        sample_ref=args.sample_ref,
        reason=args.reason,
        on=optional_on(args),
    )


def _action_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.add_action(
        store,
        args.actor,
        args.material,
        kind=args.kind,
        owner=args.owner,
        due_on=parse_date(args.due_on),
        on=optional_on(args),
    )


def _action_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.start_action(store, args.actor, args.action, on=optional_on(args))


def _action_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.complete_action(
        store,
        args.actor,
        args.action,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _action_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.cancel_action(
        store, args.actor, args.action, reason=args.reason, on=optional_on(args)
    )


def _action_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = asbestos.list_actions(
        store,
        status=args.status,
        kind=args.kind,
        material_ref=args.material,
        overdue_only=bool(args.overdue_only),
        on=optional_on(args),
    )
    return {"actions": rows, "count": len(rows)}


def _reinspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.reinspect_material(
        store,
        args.actor,
        args.material,
        inspector=args.inspector,
        condition=args.condition,
        surface_treatment=args.surface,
        accessibility=args.accessibility,
        occupancy=args.occupancy,
        activity=args.activity,
        exposure=args.exposure,
        maintenance=args.maintenance,
        inspected_on=parse_date(args.inspected_on) if args.inspected_on else None,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _removal_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.plan_removal(
        store,
        args.actor,
        args.material,
        contractor=args.contractor,
        licensed=bool(args.licensed),
        licence_ref=args.licence_ref or "",
        notified_on=parse_date(args.notified_on) if args.notified_on else None,
        planned_start_on=parse_date(args.planned_start),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _removal_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.start_removal(
        store,
        args.actor,
        args.removal,
        enclosure=bool(args.enclosure),
        on=optional_on(args),
    )


def _removal_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.complete_removal(
        store,
        args.actor,
        args.removal,
        clearance_cert_ref=args.clearance_ref,
        air_test_result=args.air_test,
        waste_consignment_ref=args.waste_ref,
        cost_cents=parse_money_cents(args.cost),
        on=optional_on(args),
    )


def _removal_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.cancel_removal(
        store, args.actor, args.removal, reason=args.reason, on=optional_on(args)
    )


def _removal_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = asbestos.list_removals(
        store,
        status=args.status,
        material_ref=args.material,
        on=optional_on(args),
    )
    return {"removals": rows, "count": len(rows)}


def _removal_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.show_removal(store, args.removal, on=optional_on(args))


def _permit_check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.permit_check(
        store,
        location_kind=args.location_kind,
        ref=args.ref,
        label=args.label or "",
        intrusive=not args.non_intrusive,
        on=optional_on(args),
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.due_list(
        store,
        on=optional_on(args),
        within_days=args.within_days if args.within_days is not None else 90,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return asbestos.report(store, on=optional_on(args))


def _priority_args(parser: argparse.ArgumentParser, *, required: bool) -> None:
    for name in ("occupancy", "activity", "exposure", "maintenance"):
        parser.add_argument(
            f"--{name}", type=int, required=required, help="priority factor 0-3"
        )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "asbestos", help="asbestos register, management and removal"
    )
    sub = cmd.add_subparsers(dest="asbestos_command", required=True)

    scoring = sub.add_parser("scoring", help="show the assessment scoring tables")
    scoring.set_defaults(handler=_scoring)

    survey = sub.add_parser("survey-add", help="commission a survey")
    survey.add_argument(
        "--kind",
        required=True,
        help="management, refurbishment or demolition",
    )
    survey.add_argument(
        "--location-kind",
        required=True,
        help="station, locomotive, vehicle, structure or building",
    )
    survey.add_argument("--ref", help="station/locomotive/vehicle/structure ref")
    survey.add_argument("--label", help="building label or location label")
    survey.add_argument("--surveyor", required=True)
    survey.add_argument("--notes")
    survey.add_argument("--on")
    survey.set_defaults(handler=_survey_add)

    start = sub.add_parser("survey-start", help="start a commissioned survey")
    start.add_argument("survey")
    start.add_argument("--on")
    start.set_defaults(handler=_survey_start)

    report = sub.add_parser("survey-report", help="report a survey's findings")
    report.add_argument("survey")
    report.add_argument("--report-ref", required=True)
    report.add_argument("--on")
    report.set_defaults(handler=_survey_report)

    close = sub.add_parser("survey-close", help="close a reported survey")
    close.add_argument("survey")
    close.add_argument("--on")
    close.set_defaults(handler=_survey_close)

    cancel = sub.add_parser("survey-cancel", help="cancel an unreported survey")
    cancel.add_argument("survey")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_survey_cancel)

    slist = sub.add_parser("survey-list", help="list surveys")
    slist.add_argument("--status")
    slist.add_argument("--kind")
    slist.add_argument("--location-kind")
    slist.add_argument("--on")
    slist.set_defaults(handler=_survey_list)

    sshow = sub.add_parser("survey-show", help="show a survey and its materials")
    sshow.add_argument("survey")
    sshow.add_argument("--on")
    sshow.set_defaults(handler=_survey_show)

    material = sub.add_parser("material-add", help="record a material found")
    material.add_argument("survey")
    material.add_argument(
        "--product",
        required=True,
        help="lagging, sprayed_coating, loose_fill, insulation_board,"
        " gasket, rope_seal, cement_sheet, floor_tile,"
        " textured_coating or bitumen_felt",
    )
    material.add_argument(
        "--fibre",
        required=True,
        help="chrysotile, amosite, crocidolite or unknown_presumed",
    )
    material.add_argument("--identification", help="confirmed or presumed")
    material.add_argument("--detail", required=True, help="where exactly it is")
    material.add_argument("--extent", required=True, help="e.g. 12.5")
    material.add_argument("--unit", required=True, help="m2, m3, m or item")
    material.add_argument(
        "--condition",
        required=True,
        help="good, minor_damage, damaged or badly_damaged",
    )
    material.add_argument(
        "--surface",
        required=True,
        help="sealed, painted, unsealed or exposed_friable",
    )
    material.add_argument(
        "--accessibility",
        help="accessible, occasional, restricted or inaccessible",
    )
    _priority_args(material, required=False)
    material.add_argument("--notes")
    material.add_argument("--on")
    material.set_defaults(handler=_material_add)

    assess = sub.add_parser("material-assess", help="priority-assess a material")
    assess.add_argument("material")
    _priority_args(assess, required=True)
    assess.add_argument("--on")
    assess.set_defaults(handler=_material_assess)

    mlist = sub.add_parser("material-list", help="list register materials")
    mlist.add_argument("--status")
    mlist.add_argument("--risk-band")
    mlist.add_argument("--identification")
    mlist.add_argument("--location-kind")
    mlist.add_argument("--overdue-only", action="store_true")
    mlist.add_argument("--on")
    mlist.set_defaults(handler=_material_list)

    mshow = sub.add_parser("material-show", help="show a material in full")
    mshow.add_argument("material")
    mshow.add_argument("--on")
    mshow.set_defaults(handler=_material_show)

    sample = sub.add_parser("sample-add", help="record a lab sample result")
    sample.add_argument("material")
    sample.add_argument("--sampler", required=True)
    sample.add_argument("--lab-ref", required=True)
    sample.add_argument(
        "--result",
        required=True,
        help="chrysotile, amosite, crocidolite or none_detected",
    )
    sample.add_argument("--sampled-on")
    sample.add_argument("--notes")
    sample.add_argument("--on")
    sample.set_defaults(handler=_sample_add)

    downgrade = sub.add_parser(
        "material-downgrade", help="downgrade to not-asbestos on a sample"
    )
    downgrade.add_argument("material")
    downgrade.add_argument("--sample-ref", required=True)
    downgrade.add_argument("--reason", required=True)
    downgrade.add_argument("--on")
    downgrade.set_defaults(handler=_material_downgrade)

    action = sub.add_parser("action-add", help="add a management action")
    action.add_argument("material")
    action.add_argument(
        "--kind",
        required=True,
        help="monitor, encapsulate, enclose, remove or restrict_access",
    )
    action.add_argument("--owner", required=True)
    action.add_argument("--due-on", required=True)
    action.add_argument("--on")
    action.set_defaults(handler=_action_add)

    astart = sub.add_parser("action-start", help="start a management action")
    astart.add_argument("action")
    astart.add_argument("--on")
    astart.set_defaults(handler=_action_start)

    acomplete = sub.add_parser("action-complete", help="complete an action")
    acomplete.add_argument("action")
    acomplete.add_argument("--notes")
    acomplete.add_argument("--on")
    acomplete.set_defaults(handler=_action_complete)

    acancel = sub.add_parser("action-cancel", help="cancel an action")
    acancel.add_argument("action")
    acancel.add_argument("--reason", required=True)
    acancel.add_argument("--on")
    acancel.set_defaults(handler=_action_cancel)

    alist = sub.add_parser("action-list", help="list management actions")
    alist.add_argument("--status")
    alist.add_argument("--kind")
    alist.add_argument("--material")
    alist.add_argument("--overdue-only", action="store_true")
    alist.add_argument("--on")
    alist.set_defaults(handler=_action_list)

    reinspect = sub.add_parser("reinspect", help="reinspect a material")
    reinspect.add_argument("material")
    reinspect.add_argument("--inspector", required=True)
    reinspect.add_argument(
        "--condition",
        required=True,
        help="good, minor_damage, damaged or badly_damaged",
    )
    reinspect.add_argument(
        "--surface",
        required=True,
        help="sealed, painted, unsealed or exposed_friable",
    )
    reinspect.add_argument("--accessibility")
    _priority_args(reinspect, required=False)
    reinspect.add_argument("--inspected-on")
    reinspect.add_argument("--notes")
    reinspect.add_argument("--on")
    reinspect.set_defaults(handler=_reinspect)

    removal = sub.add_parser("removal-add", help="plan a removal job")
    removal.add_argument("material")
    removal.add_argument("--contractor", required=True)
    removal.add_argument("--licensed", action="store_true")
    removal.add_argument("--licence-ref")
    removal.add_argument("--notified-on")
    removal.add_argument("--planned-start", required=True)
    removal.add_argument("--notes")
    removal.add_argument("--on")
    removal.set_defaults(handler=_removal_add)

    rstart = sub.add_parser("removal-start", help="start a removal job")
    rstart.add_argument("removal")
    rstart.add_argument("--enclosure", action="store_true")
    rstart.add_argument("--on")
    rstart.set_defaults(handler=_removal_start)

    rcomplete = sub.add_parser(
        "removal-complete", help="complete a removal on clearance"
    )
    rcomplete.add_argument("removal")
    rcomplete.add_argument("--clearance-ref", required=True)
    rcomplete.add_argument("--air-test", required=True, help="pass or fail")
    rcomplete.add_argument("--waste-ref", required=True)
    rcomplete.add_argument("--cost", required=True, help="e.g. 8500.00")
    rcomplete.add_argument("--on")
    rcomplete.set_defaults(handler=_removal_complete)

    rcancel = sub.add_parser("removal-cancel", help="cancel a planned removal")
    rcancel.add_argument("removal")
    rcancel.add_argument("--reason", required=True)
    rcancel.add_argument("--on")
    rcancel.set_defaults(handler=_removal_cancel)

    rlist = sub.add_parser("removal-list", help="list removal jobs")
    rlist.add_argument("--status")
    rlist.add_argument("--material")
    rlist.add_argument("--on")
    rlist.set_defaults(handler=_removal_list)

    rshow = sub.add_parser("removal-show", help="show a removal job")
    rshow.add_argument("removal")
    rshow.add_argument("--on")
    rshow.set_defaults(handler=_removal_show)

    permit = sub.add_parser("permit-check", help="may work proceed at this location?")
    permit.add_argument(
        "--location-kind",
        required=True,
        help="station, locomotive, vehicle, structure or building",
    )
    permit.add_argument("--ref")
    permit.add_argument("--label")
    permit.add_argument("--non-intrusive", action="store_true")
    permit.add_argument("--on")
    permit.set_defaults(handler=_permit_check)

    due = sub.add_parser("due", help="due reinspections, actions, removals")
    due.add_argument("--within-days", type=int)
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report_cmd = sub.add_parser("report", help="register totals and spend")
    report_cmd.add_argument("--on")
    report_cmd.set_defaults(handler=_report)
