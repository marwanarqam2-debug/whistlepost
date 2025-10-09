"""CLI handlers for winter operations: snow, ice and standby."""

from __future__ import annotations

import argparse
from datetime import datetime
from typing import Any

from . import winterops
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return winterops.parse_moment(value) if value else None


def _moment(value: str) -> datetime:
    return winterops.parse_moment(value)


def _money(value: str | None) -> int:
    return parse_money_cents(value) if value else 0


def _plan_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_plan(
        store,
        args.actor,
        code=args.code,
        season_label=args.season,
        starts_on=parse_date(args.starts),
        ends_on=parse_date(args.ends),
        coordinator_ref=args.coordinator,
        suspend_depth_mm=args.suspend_depth or winterops.DEFAULT_SUSPEND_DEPTH_MM,
        reopen_depth_mm=args.reopen_depth
        if args.reopen_depth is not None
        else winterops.DEFAULT_REOPEN_DEPTH_MM,
        trigger_temp_c_x10=args.trigger_temp_x10
        if args.trigger_temp_x10 is not None
        else winterops.DEFAULT_TRIGGER_TEMP_C_X10,
        trigger_snow_mm=args.trigger_snow or winterops.DEFAULT_TRIGGER_SNOW_MM,
        budget_cents=_money(args.budget),
        notes=args.notes or "",
        at=_at(args),
    )


def _plan_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_plans(store, status=args.status, at=_at(args))
    return {"winter_plans": rows, "count": len(rows)}


def _plan_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_plan(store, args.plan, at=_at(args))


def _plan_item_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_plan_item(
        store,
        args.actor,
        plan_ref=args.plan,
        kind=args.kind,
        description=args.description,
        owner_ref=args.owner,
        due_on=parse_date(args.due),
        station_ref=args.station,
        section_ref=args.section,
        at=_at(args),
    )


def _plan_item_set(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.set_plan_item(
        store,
        args.actor,
        args.item,
        args.status,
        by_ref=args.by,
        evidence=args.evidence or "",
        cost_cents=_money(args.cost),
        at=_at(args),
    )


def _plan_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.set_plan_status(
        store,
        args.actor,
        args.plan,
        args.status,
        by_ref=args.by,
        reason=args.reason or "",
        at=_at(args),
    )


def _plough_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_plough(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        kind=args.kind,
        home_station_ref=args.station,
        blade_width_mm=args.blade_width,
        max_depth_mm=args.max_depth,
        exam_due_on=parse_date(args.exam_due),
        locomotive_ref=args.locomotive,
        vehicle_ref=args.vehicle,
        notes=args.notes or "",
        at=_at(args),
    )


def _plough_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_ploughs(store, status=args.status, at=_at(args))
    return {"winter_ploughs": rows, "count": len(rows)}


def _plough_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_plough(store, args.plough, at=_at(args))


def _plough_exam(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.record_plough_exam(
        store,
        args.actor,
        args.plough,
        examiner_ref=args.by,
        result=args.result,
        blade_wear_mm=args.blade_wear or 0,
        next_due_on=parse_date(args.next_due) if args.next_due else None,
        findings=args.findings or "",
        cost_cents=_money(args.cost),
        at=_at(args),
    )


def _plough_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.set_plough_status(
        store, args.actor, args.plough, args.status, by_ref=args.by, at=_at(args)
    )


def _heater_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_heater(
        store,
        args.actor,
        code=args.code,
        station_ref=args.station,
        points_label=args.points,
        kind=args.kind,
        installed_on=optional_on(args),
        notes=args.notes or "",
        at=_at(args),
    )


def _heater_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_heaters(store, status=args.status, at=_at(args))
    return {"winter_heaters": rows, "count": len(rows)}


def _heater_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_heater(store, args.heater, at=_at(args))


def _heater_test(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.record_heater_test(
        store,
        args.actor,
        args.heater,
        tester_ref=args.by,
        result=args.result,
        rail_temp_c_x10=args.rail_temp_x10,
        findings=args.findings or "",
        at=_at(args),
    )


def _heater_fault(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.report_heater_fault(
        store,
        args.actor,
        args.heater,
        reported_by_ref=args.by,
        fault_kind=args.fault_kind,
        severity=args.severity,
        at=_at(args),
    )


def _heater_manual(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.manual_clear_heater(
        store, args.actor, args.fault, by_ref=args.by, at=_at(args)
    )


def _heater_repair(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.repair_heater_fault(
        store,
        args.actor,
        args.fault,
        by_ref=args.by,
        repair_notes=args.notes,
        cost_cents=_money(args.cost),
        isolate=args.isolate,
        at=_at(args),
    )


def _heater_faults(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_heater_faults(store, open_only=args.open)
    return {"winter_heater_faults": rows, "count": len(rows)}


def _water_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_water_point(
        store,
        args.actor,
        code=args.code,
        station_ref=args.station,
        kind=args.kind,
        location=args.location,
        lagged=args.lagged,
        notes=args.notes or "",
    )


def _water_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_water_points(store, status=args.status)
    return {"winter_water_points": rows, "count": len(rows)}


def _water_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_water_point(store, args.water_point)


def _freeze(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.report_freeze(
        store,
        args.actor,
        args.water_point,
        reported_by_ref=args.by,
        temp_c_x10=args.temp_x10,
        severity=args.severity,
        burst=args.burst,
        notes=args.notes or "",
        at=_at(args),
    )


def _freeze_update(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.update_freeze(
        store,
        args.actor,
        args.freeze,
        args.status,
        by_ref=args.by,
        thaw_method=args.thaw_method or "",
        cost_cents=_money(args.cost),
        lagged=True if args.lagged else None,
        at=_at(args),
    )


def _deicer_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_deicer_store(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        station_ref=args.station,
        keeper_ref=args.keeper,
        material=args.material,
        min_level=args.min_level if args.min_level is not None else 500,
        capacity=args.capacity if args.capacity is not None else 10000,
        notes=args.notes or "",
        at=_at(args),
    )


def _deicer_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_deicer_stores(store, status=args.status)
    return {"winter_deicer_stores": rows, "count": len(rows)}


def _deicer_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_deicer_store(store, args.store)


def _deicer_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.set_deicer_store_status(
        store,
        args.actor,
        args.store,
        args.status,
        by_ref=args.by,
        reason=args.reason or "",
        at=_at(args),
    )


def _deicer_receive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.receive_deicer(
        store,
        args.actor,
        args.store,
        quantity=args.quantity,
        by_ref=args.by,
        unit_cost_cents=_money(args.unit_cost),
        reason=args.reason or "",
        at=_at(args),
    )


def _deicer_issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.issue_deicer(
        store,
        args.actor,
        args.store,
        quantity=args.quantity,
        by_ref=args.by,
        section_ref=args.section,
        station_ref=args.station,
        reason=args.reason or "",
        at=_at(args),
    )


def _deicer_return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.return_deicer(
        store,
        args.actor,
        args.store,
        quantity=args.quantity,
        by_ref=args.by,
        reason=args.reason or "",
        at=_at(args),
    )


def _deicer_spoil(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.spoil_deicer(
        store,
        args.actor,
        args.store,
        quantity=args.quantity,
        by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _deicer_transfer(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.transfer_deicer(
        store,
        args.actor,
        args.store,
        to_ref=args.to,
        quantity=args.quantity,
        by_ref=args.by,
        reason=args.reason or "",
        at=_at(args),
    )


def _deicer_stocktake(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.stocktake_deicer(
        store,
        args.actor,
        args.store,
        counted=args.counted,
        by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _deicer_movements(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_deicer_movements(store, store_ref=args.store, kind=args.kind)
    return {"winter_deicer_movements": rows, "count": len(rows)}


def _low_stock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.low_stock(store)


def _forecast_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.record_forecast(
        store,
        args.actor,
        source=args.source,
        valid_from=_moment(args.valid_from),
        valid_to=_moment(args.valid_to),
        min_temp_c_x10=args.min_temp_x10,
        snow_mm=args.snow or 0,
        ice_risk=args.ice_risk,
        wind_kmh=args.wind or 0,
        plan_ref=args.plan,
        recorded_by_ref=args.by,
        notes=args.notes or "",
        at=_at(args),
    )


def _forecast_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_forecasts(store, status=args.status, at=_at(args))
    return {"winter_forecasts": rows, "count": len(rows)}


def _forecast_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_forecast(store, args.forecast, at=_at(args))


def _forecast_supersede(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.supersede_forecast(
        store,
        args.actor,
        args.forecast,
        by_forecast_ref=args.by_forecast,
        by_ref=args.by,
        at=_at(args),
    )


def _standby_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_standby(
        store,
        args.actor,
        plan_ref=args.plan,
        forecast_ref=args.forecast,
        station_ref=args.station,
        coordinator_ref=args.coordinator,
        starts_at=_moment(args.starts),
        ends_at=_moment(args.ends),
        notes=args.notes or "",
        at=_at(args),
    )


def _standby_crew(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_standby_crew(
        store,
        args.actor,
        args.standby,
        person_ref=args.person,
        role=args.role,
        at=_at(args),
    )


def _standby_crew_set(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.set_standby_crew(
        store,
        args.actor,
        args.standby,
        person_ref=args.person,
        status=args.status,
        minutes_worked=args.minutes,
        at=_at(args),
    )


def _standby_stand_down(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.stand_down_standby(
        store,
        args.actor,
        args.standby,
        by_ref=args.by,
        reason=args.reason,
        cancel=args.cancel,
        at=_at(args),
    )


def _standby_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_standby(store, status=args.status)
    return {"winter_standby": rows, "count": len(rows)}


def _standby_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_standby(store, args.standby)


def _reading_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.record_snow_reading(
        store,
        args.actor,
        measured_by_ref=args.by,
        depth_mm=args.depth,
        station_ref=args.station,
        section_ref=args.section,
        drift_mm=args.drift or 0,
        temp_c_x10=args.temp_x10,
        method=args.method,
        weather_ref=args.weather,
        notes=args.notes or "",
        at=_at(args),
    )


def _reading_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_snow_readings(
        store, section_ref=args.section, station_ref=args.station
    )
    return {"winter_snow_readings": rows, "count": len(rows)}


def _run_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.plan_clearance_run(
        store,
        args.actor,
        section_ref=args.section,
        plough_ref=args.plough,
        driver_ref=args.driver,
        planned_at=_moment(args.planned),
        depth_before_mm=args.depth_before,
        guard_ref=args.guard,
        locomotive_ref=args.locomotive,
        plan_ref=args.plan,
        standby_ref=args.standby,
        notes=args.notes or "",
        at=_at(args),
    )


def _run_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.start_clearance_run(store, args.actor, args.run, at=_at(args))


def _run_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.complete_clearance_run(
        store,
        args.actor,
        args.run,
        depth_after_mm=args.depth_after,
        passes=args.passes,
        result=args.result,
        cost_cents=_money(args.cost),
        deicer_store_ref=args.deicer_store,
        deicer_quantity=args.deicer_quantity or 0,
        by_ref=args.by,
        at=_at(args),
    )


def _run_abandon(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.abandon_clearance_run(
        store,
        args.actor,
        args.run,
        reason=args.reason,
        cancel=args.cancel,
        at=_at(args),
    )


def _run_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_clearance_runs(
        store, status=args.status, section_ref=args.section
    )
    return {"winter_clearance_runs": rows, "count": len(rows)}


def _run_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_clearance_run(store, args.run)


def _ice_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.record_ice_inspection(
        store,
        args.actor,
        location_kind=args.location_kind,
        location=args.location,
        inspector_ref=args.by,
        risk=args.risk,
        station_ref=args.station,
        section_ref=args.section,
        icicle_max_mm=args.icicle or 0,
        ice_on_rail=args.ice_on_rail,
        action=args.action,
        next_due_at=_moment(args.next_due) if args.next_due else None,
        notes=args.notes or "",
        at=_at(args),
    )


def _ice_clear(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.clear_ice_inspection(
        store,
        args.actor,
        args.inspection,
        by_ref=args.by,
        cost_cents=_money(args.cost),
        at=_at(args),
    )


def _ice_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_ice_inspections(store, open_only=args.open, at=_at(args))
    return {"winter_ice_inspections": rows, "count": len(rows)}


def _suspend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.suspend_section(
        store,
        args.actor,
        decided_by_ref=args.by,
        reason=args.reason,
        section_ref=args.section,
        plan_ref=args.plan,
        depth_mm=args.depth,
        notes=args.notes or "",
        at=_at(args),
    )


def _reopen(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.reopen_section(
        store,
        args.actor,
        args.suspension,
        decided_by_ref=args.by,
        speed_limit_kmh=args.speed_limit,
        at=_at(args),
    )


def _suspensions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_suspensions(store, status=args.status, at=_at(args))
    return {"winter_suspensions": rows, "count": len(rows)}


def _section_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.section_winter_status(store, args.section, at=_at(args))


def _review_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_review(
        store,
        args.actor,
        plan_ref=args.plan,
        chair_ref=args.chair,
        event_from=_moment(args.event_from),
        event_to=_moment(args.event_to),
        findings=args.findings or "",
        at=_at(args),
    )


def _review_action(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.add_review_action(
        store,
        args.actor,
        args.review,
        title=args.title,
        owner_ref=args.owner,
        due_on=parse_date(args.due),
        at=_at(args),
    )


def _review_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.complete_review_action(
        store,
        args.actor,
        args.action,
        by_ref=args.by,
        completion=args.completion,
        waived=args.waived,
        at=_at(args),
    )


def _review_finalise(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.finalise_review(
        store,
        args.actor,
        args.review,
        by_ref=args.by,
        findings=args.findings or "",
        at=_at(args),
    )


def _review_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = winterops.list_reviews(store, status=args.status, at=_at(args))
    return {"winter_reviews": rows, "count": len(rows)}


def _review_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.show_review(store, args.review, at=_at(args))


def _costs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.winter_costs(
        store, from_at=_moment(args.from_at), to_at=_moment(args.to_at)
    )


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.due_list(store, at=_at(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return winterops.report(store, at=_at(args))


def _at_arg(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--at", help="YYYY-MM-DDTHH:MM")


def _by_arg(parser: argparse.ArgumentParser, help_text: str = "person code") -> None:
    parser.add_argument("--by", required=True, help=help_text)


def _sub(
    sub: argparse._SubParsersAction[Any], name: str, help_text: str, handler: Any
) -> argparse.ArgumentParser:
    parser: argparse.ArgumentParser = sub.add_parser(name, help=help_text)
    parser.set_defaults(handler=handler)
    return parser


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("winter", help="winter operations: snow and ice")
    sub = cmd.add_subparsers(dest="winter_command", required=True)

    plan = sub.add_parser("plan", help="season readiness plans")
    psub = plan.add_subparsers(dest="winter_plan_command", required=True)
    add = _sub(psub, "add", "open a season plan", _plan_add)
    add.add_argument("code")
    add.add_argument("season", help="season label")
    add.add_argument("--starts", required=True, help="YYYY-MM-DD")
    add.add_argument("--ends", required=True, help="YYYY-MM-DD")
    add.add_argument("--coordinator", required=True, help="person code")
    add.add_argument("--suspend-depth", type=int, help="mm")
    add.add_argument("--reopen-depth", type=int, help="mm")
    add.add_argument("--trigger-temp-x10", type=int, help="tenths of a degree")
    add.add_argument("--trigger-snow", type=int, help="mm")
    add.add_argument("--budget", help="money amount")
    add.add_argument("--notes")
    _at_arg(add)
    listing = _sub(psub, "list", "list plans", _plan_list)
    listing.add_argument("--status", choices=tuple(winterops.PLAN_STATUSES))
    _at_arg(listing)
    show = _sub(psub, "show", "show one plan and its readiness", _plan_show)
    show.add_argument("plan")
    _at_arg(show)
    item = _sub(psub, "item-add", "add a checklist item", _plan_item_add)
    item.add_argument("plan")
    item.add_argument("--kind", choices=winterops.PLAN_ITEM_KINDS, required=True)
    item.add_argument("--description", required=True)
    item.add_argument("--owner", required=True, help="person code")
    item.add_argument("--due", required=True, help="YYYY-MM-DD")
    item.add_argument("--station")
    item.add_argument("--section")
    _at_arg(item)
    settle = _sub(psub, "item-set", "settle a checklist item", _plan_item_set)
    settle.add_argument("item")
    settle.add_argument("status", choices=winterops.PLAN_ITEM_STATUSES[1:])
    _by_arg(settle)
    settle.add_argument("--evidence")
    settle.add_argument("--cost")
    _at_arg(settle)
    status = _sub(psub, "status", "move a plan through its states", _plan_status)
    status.add_argument("plan")
    status.add_argument("status", choices=tuple(winterops.PLAN_STATUSES))
    _by_arg(status)
    status.add_argument("--reason")
    _at_arg(status)

    plough = sub.add_parser("plough", help="snowploughs and blade exams")
    qsub = plough.add_subparsers(dest="winter_plough_command", required=True)
    add = _sub(qsub, "add", "register a snowplough", _plough_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", choices=winterops.PLOUGH_KINDS, required=True)
    add.add_argument("--station", required=True, help="home station code")
    add.add_argument("--blade-width", type=int, required=True, help="mm")
    add.add_argument("--max-depth", type=int, required=True, help="mm")
    add.add_argument("--exam-due", required=True, help="YYYY-MM-DD")
    add.add_argument("--locomotive")
    add.add_argument("--vehicle")
    add.add_argument("--notes")
    _at_arg(add)
    listing = _sub(qsub, "list", "list snowploughs", _plough_list)
    listing.add_argument("--status", choices=tuple(winterops.PLOUGH_STATUSES))
    _at_arg(listing)
    show = _sub(qsub, "show", "show one snowplough", _plough_show)
    show.add_argument("plough")
    _at_arg(show)
    exam = _sub(qsub, "exam", "record a blade exam", _plough_exam)
    exam.add_argument("plough")
    exam.add_argument("result", choices=("pass", "fail"))
    _by_arg(exam, "examiner person code")
    exam.add_argument("--blade-wear", type=int, help="mm")
    exam.add_argument("--next-due", help="YYYY-MM-DD")
    exam.add_argument("--findings")
    exam.add_argument("--cost")
    _at_arg(exam)
    status = _sub(qsub, "status", "change plough status", _plough_status)
    status.add_argument("plough")
    status.add_argument("status", choices=tuple(winterops.PLOUGH_STATUSES))
    _by_arg(status)
    _at_arg(status)

    heater = sub.add_parser("heater", help="points heaters and faults")
    hsub = heater.add_subparsers(dest="winter_heater_command", required=True)
    add = _sub(hsub, "add", "register a points heater", _heater_add)
    add.add_argument("code")
    add.add_argument("--station", required=True)
    add.add_argument("--points", required=True, help="points label")
    add.add_argument("--kind", choices=winterops.HEATER_KINDS, default="electric")
    add.add_argument("--on", help="installed date YYYY-MM-DD")
    add.add_argument("--notes")
    _at_arg(add)
    listing = _sub(hsub, "list", "list heaters", _heater_list)
    listing.add_argument("--status", choices=winterops.HEATER_STATUSES)
    _at_arg(listing)
    show = _sub(hsub, "show", "show one heater", _heater_show)
    show.add_argument("heater")
    _at_arg(show)
    test = _sub(hsub, "test", "test a heater", _heater_test)
    test.add_argument("heater")
    test.add_argument("result", choices=("pass", "fail"))
    _by_arg(test, "tester person code")
    test.add_argument("--rail-temp-x10", type=int)
    test.add_argument("--findings")
    _at_arg(test)
    fault = _sub(hsub, "fault", "report a heater fault", _heater_fault)
    fault.add_argument("heater")
    fault.add_argument(
        "--fault-kind", choices=winterops.HEATER_FAULT_KINDS, required=True
    )
    fault.add_argument("--severity", choices=winterops.SEVERITIES, default="major")
    _by_arg(fault, "reporter person code")
    _at_arg(fault)
    manual = _sub(hsub, "manual-clear", "hand-clear points on a fault", _heater_manual)
    manual.add_argument("fault")
    _by_arg(manual)
    _at_arg(manual)
    repair = _sub(hsub, "repair", "repair or isolate a fault", _heater_repair)
    repair.add_argument("fault")
    _by_arg(repair, "repairer person code")
    repair.add_argument("--notes", required=True)
    repair.add_argument("--cost")
    repair.add_argument("--isolate", action="store_true")
    _at_arg(repair)
    faults = _sub(hsub, "faults", "list heater faults", _heater_faults)
    faults.add_argument("--open", action="store_true")

    water = sub.add_parser("water", help="water points and freezes")
    wsub = water.add_subparsers(dest="winter_water_command", required=True)
    add = _sub(wsub, "add", "register a water point", _water_add)
    add.add_argument("code")
    add.add_argument("--station", required=True)
    add.add_argument("--kind", choices=winterops.WATER_KINDS, required=True)
    add.add_argument("--location", required=True)
    add.add_argument("--lagged", action="store_true")
    add.add_argument("--notes")
    listing = _sub(wsub, "list", "list water points", _water_list)
    listing.add_argument(
        "--status", choices=("in_service", "frozen", "thawing", "isolated")
    )
    show = _sub(wsub, "show", "show one water point", _water_show)
    show.add_argument("water_point")
    freeze = _sub(wsub, "freeze", "report a freeze", _freeze)
    freeze.add_argument("water_point")
    _by_arg(freeze, "reporter person code")
    freeze.add_argument("--temp-x10", type=int, required=True)
    freeze.add_argument("--severity", choices=winterops.SEVERITIES, default="major")
    freeze.add_argument("--burst", action="store_true")
    freeze.add_argument("--notes")
    _at_arg(freeze)
    update = _sub(wsub, "update-freeze", "thaw, restore or isolate", _freeze_update)
    update.add_argument("freeze")
    update.add_argument("status", choices=("thawing", "restored", "isolated"))
    _by_arg(update)
    update.add_argument("--thaw-method", choices=winterops.THAW_METHODS)
    update.add_argument("--cost")
    update.add_argument("--lagged", action="store_true")
    _at_arg(update)

    deicer = sub.add_parser("deicer", help="salt and de-icer stores")
    dsub = deicer.add_subparsers(dest="winter_deicer_command", required=True)
    add = _sub(dsub, "add", "register a de-icer store", _deicer_add)
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--station", required=True)
    add.add_argument("--keeper", required=True, help="person code")
    add.add_argument("--material", choices=winterops.MATERIALS, default="rock_salt")
    add.add_argument("--min-level", type=int)
    add.add_argument("--capacity", type=int)
    add.add_argument("--notes")
    _at_arg(add)
    listing = _sub(dsub, "list", "list de-icer stores", _deicer_list)
    listing.add_argument("--status", choices=("active", "closed"))
    show = _sub(dsub, "show", "show one de-icer store", _deicer_show)
    show.add_argument("store")
    status = _sub(dsub, "status", "close or reopen a store", _deicer_status)
    status.add_argument("store")
    status.add_argument("status", choices=("active", "closed"))
    _by_arg(status)
    status.add_argument("--reason")
    _at_arg(status)
    for name, help_text, handler in (
        ("receive", "book stock in", _deicer_receive),
        ("issue", "issue stock to a section or station", _deicer_issue),
        ("return", "take unused stock back", _deicer_return),
        ("spoil", "write off spoiled stock", _deicer_spoil),
    ):
        parser = _sub(dsub, name, help_text, handler)
        parser.add_argument("store")
        parser.add_argument("--quantity", type=int, required=True)
        _by_arg(parser)
        if name == "receive":
            parser.add_argument("--unit-cost", help="cost per kg/litre")
        if name == "issue":
            parser.add_argument("--section")
            parser.add_argument("--station")
        parser.add_argument("--reason", required=(name == "spoil"))
        _at_arg(parser)
    transfer = _sub(dsub, "transfer", "move stock between stores", _deicer_transfer)
    transfer.add_argument("store")
    transfer.add_argument("--to", required=True, help="destination store code")
    transfer.add_argument("--quantity", type=int, required=True)
    _by_arg(transfer)
    transfer.add_argument("--reason")
    _at_arg(transfer)
    stocktake = _sub(dsub, "stocktake", "count the pile", _deicer_stocktake)
    stocktake.add_argument("store")
    stocktake.add_argument("--counted", type=int, required=True)
    _by_arg(stocktake, "counter person code")
    stocktake.add_argument("--reason", required=True)
    _at_arg(stocktake)
    movements = _sub(dsub, "movements", "the movement ledger", _deicer_movements)
    movements.add_argument("--store")
    movements.add_argument("--kind")
    _sub(dsub, "low-stock", "stores below minimum", _low_stock)

    forecast = sub.add_parser("forecast", help="winter forecasts")
    fsub = forecast.add_subparsers(dest="winter_forecast_command", required=True)
    record = _sub(fsub, "record", "record a forecast", _forecast_record)
    record.add_argument("--source", required=True)
    record.add_argument("--valid-from", required=True, help="YYYY-MM-DDTHH:MM")
    record.add_argument("--valid-to", required=True, help="YYYY-MM-DDTHH:MM")
    record.add_argument("--min-temp-x10", type=int, required=True)
    record.add_argument("--snow", type=int, help="mm")
    record.add_argument("--ice-risk", choices=winterops.ICE_RISKS, default="low")
    record.add_argument("--wind", type=int, help="km/h")
    record.add_argument("--plan")
    _by_arg(record, "recorder person code")
    record.add_argument("--notes")
    _at_arg(record)
    listing = _sub(fsub, "list", "list forecasts", _forecast_list)
    listing.add_argument("--status", choices=("issued", "superseded", "expired"))
    _at_arg(listing)
    show = _sub(fsub, "show", "show one forecast", _forecast_show)
    show.add_argument("forecast")
    _at_arg(show)
    supersede = _sub(fsub, "supersede", "replace a forecast", _forecast_supersede)
    supersede.add_argument("forecast")
    supersede.add_argument("--by-forecast", required=True)
    _by_arg(supersede)
    _at_arg(supersede)

    standby = sub.add_parser("standby", help="standby rosters")
    ssub = standby.add_subparsers(dest="winter_standby_command", required=True)
    add = _sub(ssub, "add", "roster standby", _standby_add)
    add.add_argument("--plan", required=True)
    add.add_argument("--forecast", required=True)
    add.add_argument("--station", required=True)
    add.add_argument("--coordinator", required=True)
    add.add_argument("--starts", required=True, help="YYYY-MM-DDTHH:MM")
    add.add_argument("--ends", required=True, help="YYYY-MM-DDTHH:MM")
    add.add_argument("--notes")
    _at_arg(add)
    crew = _sub(ssub, "crew", "add a person to standby", _standby_crew)
    crew.add_argument("standby")
    crew.add_argument("--person", required=True)
    crew.add_argument("--role", choices=winterops.STANDBY_ROLES, required=True)
    _at_arg(crew)
    crew_set = _sub(
        ssub, "crew-set", "confirm/call/stand down a person", _standby_crew_set
    )
    crew_set.add_argument("standby")
    crew_set.add_argument("--person", required=True)
    crew_set.add_argument(
        "status", choices=("confirmed", "unavailable", "stood_down", "called")
    )
    crew_set.add_argument("--minutes", type=int, help="minutes worked")
    _at_arg(crew_set)
    down = _sub(ssub, "stand-down", "stand a roster down", _standby_stand_down)
    down.add_argument("standby")
    _by_arg(down, "coordinator person code")
    down.add_argument("--reason", required=True)
    down.add_argument("--cancel", action="store_true")
    _at_arg(down)
    listing = _sub(ssub, "list", "list standby rosters", _standby_list)
    listing.add_argument(
        "--status", choices=("rostered", "confirmed", "stood_down", "cancelled")
    )
    show = _sub(ssub, "show", "show one standby roster", _standby_show)
    show.add_argument("standby")

    reading = _sub(sub, "reading", "record a snow depth reading", _reading_record)
    reading.add_argument("--depth", type=int, required=True, help="mm")
    reading.add_argument("--station")
    reading.add_argument("--section")
    reading.add_argument("--drift", type=int, help="mm")
    reading.add_argument("--temp-x10", type=int)
    reading.add_argument("--method", choices=winterops.READING_METHODS, default="probe")
    reading.add_argument("--weather", help="weather observation code")
    _by_arg(reading, "measurer person code")
    reading.add_argument("--notes")
    _at_arg(reading)
    readings = _sub(sub, "readings", "list snow readings", _reading_list)
    readings.add_argument("--section")
    readings.add_argument("--station")

    run = sub.add_parser("run", help="snow clearance runs")
    rsub = run.add_subparsers(dest="winter_run_command", required=True)
    plan_run = _sub(rsub, "plan", "plan a clearance run", _run_plan)
    plan_run.add_argument("--section", required=True)
    plan_run.add_argument("--plough", required=True)
    plan_run.add_argument("--driver", required=True, help="person code")
    plan_run.add_argument("--planned", required=True, help="YYYY-MM-DDTHH:MM")
    plan_run.add_argument("--depth-before", type=int, help="mm")
    plan_run.add_argument("--guard", help="person code")
    plan_run.add_argument("--locomotive")
    plan_run.add_argument("--plan")
    plan_run.add_argument("--standby")
    plan_run.add_argument("--notes")
    _at_arg(plan_run)
    start = _sub(rsub, "start", "start a planned run", _run_start)
    start.add_argument("run")
    _at_arg(start)
    complete = _sub(rsub, "complete", "complete a running run", _run_complete)
    complete.add_argument("run")
    complete.add_argument("--depth-after", type=int, required=True, help="mm")
    complete.add_argument("--passes", type=int, required=True)
    complete.add_argument("--result", choices=winterops.RUN_RESULTS, default="cleared")
    complete.add_argument("--cost")
    complete.add_argument("--deicer-store")
    complete.add_argument("--deicer-quantity", type=int)
    _by_arg(complete)
    _at_arg(complete)
    abandon = _sub(rsub, "abandon", "abandon or cancel a run", _run_abandon)
    abandon.add_argument("run")
    abandon.add_argument("--reason", required=True)
    abandon.add_argument("--cancel", action="store_true")
    _at_arg(abandon)
    listing = _sub(rsub, "list", "list clearance runs", _run_list)
    listing.add_argument(
        "--status",
        choices=("planned", "running", "completed", "abandoned", "cancelled"),
    )
    listing.add_argument("--section")
    show = _sub(rsub, "show", "show one clearance run", _run_show)
    show.add_argument("run")

    ice = sub.add_parser("ice", help="icicle and ice inspections")
    isub = ice.add_subparsers(dest="winter_ice_command", required=True)
    record = _sub(isub, "record", "record an ice inspection", _ice_record)
    record.add_argument(
        "--location-kind", choices=winterops.ICE_LOCATION_KINDS, required=True
    )
    record.add_argument("--location", required=True)
    record.add_argument("--risk", choices=("low", "moderate", "high"), required=True)
    record.add_argument("--station")
    record.add_argument("--section")
    record.add_argument("--icicle", type=int, help="longest icicle mm")
    record.add_argument("--ice-on-rail", action="store_true")
    record.add_argument("--action", choices=winterops.ICE_ACTIONS, default="monitor")
    record.add_argument("--next-due", help="YYYY-MM-DDTHH:MM")
    _by_arg(record, "inspector person code")
    record.add_argument("--notes")
    _at_arg(record)
    clear = _sub(isub, "clear", "clear an ice inspection", _ice_clear)
    clear.add_argument("inspection")
    _by_arg(clear)
    clear.add_argument("--cost")
    _at_arg(clear)
    listing = _sub(isub, "list", "list ice inspections", _ice_list)
    listing.add_argument("--open", action="store_true")
    _at_arg(listing)

    suspend = _sub(sub, "suspend", "suspend a section or the line", _suspend)
    suspend.add_argument("--section", help="omit for the whole line")
    suspend.add_argument(
        "--reason", choices=winterops.SUSPENSION_REASONS, required=True
    )
    suspend.add_argument("--depth", type=int, help="measured mm")
    suspend.add_argument("--plan")
    _by_arg(suspend, "decider person code")
    suspend.add_argument("--notes")
    _at_arg(suspend)
    reopen = _sub(sub, "reopen", "reopen a suspended section", _reopen)
    reopen.add_argument("suspension")
    _by_arg(reopen, "decider person code")
    reopen.add_argument("--speed-limit", type=int, help="km/h")
    _at_arg(reopen)
    suspensions = _sub(sub, "suspensions", "list suspensions", _suspensions)
    suspensions.add_argument("--status", choices=("suspended", "reopened", "cancelled"))
    _at_arg(suspensions)
    section = _sub(
        sub, "section-status", "winter verdict on a section", _section_status
    )
    section.add_argument("section")
    _at_arg(section)

    review = sub.add_parser("review", help="post-event reviews")
    vsub = review.add_subparsers(dest="winter_review_command", required=True)
    add = _sub(vsub, "add", "open a post-event review", _review_add)
    add.add_argument("--plan", required=True)
    add.add_argument("--chair", required=True, help="person code")
    add.add_argument("--event-from", required=True, help="YYYY-MM-DDTHH:MM")
    add.add_argument("--event-to", required=True, help="YYYY-MM-DDTHH:MM")
    add.add_argument("--findings")
    _at_arg(add)
    action = _sub(vsub, "action", "add a review action", _review_action)
    action.add_argument("review")
    action.add_argument("--title", required=True)
    action.add_argument("--owner", required=True, help="person code")
    action.add_argument("--due", required=True, help="YYYY-MM-DD")
    _at_arg(action)
    complete = _sub(
        vsub, "complete-action", "complete a review action", _review_complete
    )
    complete.add_argument("action")
    _by_arg(complete)
    complete.add_argument("--completion", required=True)
    complete.add_argument("--waived", action="store_true")
    _at_arg(complete)
    finalise = _sub(vsub, "finalise", "finalise a review", _review_finalise)
    finalise.add_argument("review")
    _by_arg(finalise, "chair person code")
    finalise.add_argument("--findings")
    _at_arg(finalise)
    listing = _sub(vsub, "list", "list reviews", _review_list)
    listing.add_argument("--status", choices=("draft", "finalised"))
    _at_arg(listing)
    show = _sub(vsub, "show", "show one review", _review_show)
    show.add_argument("review")
    _at_arg(show)

    costs = _sub(sub, "costs", "winter costs in a window", _costs)
    costs.add_argument("--from", dest="from_at", required=True, help="YYYY-MM-DDTHH:MM")
    costs.add_argument("--to", dest="to_at", required=True, help="YYYY-MM-DDTHH:MM")
    due = _sub(sub, "due", "everything the book wants done", _due)
    _at_arg(due)
    report = _sub(sub, "report", "the whole winter book", _report)
    _at_arg(report)
