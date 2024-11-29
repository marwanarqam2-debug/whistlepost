"""CLI handlers for lineside drainage."""

from __future__ import annotations

import argparse
from typing import Any

from . import drainage
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_km_metres, parse_money_cents


def _asset_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.add_asset(
        store,
        args.actor,
        code=args.code,
        kind=args.kind,
        milepost_m=parse_km_metres(args.milepost),
        section_ref=args.section,
        station_ref=args.station,
        diameter_mm=args.diameter_mm,
        length_m=args.length_m,
        material=args.material,
        condition=args.condition,
        notes=args.notes or "",
    )


def _asset_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.set_asset_status(store, args.actor, args.asset, status=args.status)


def _assets(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = drainage.list_assets(
        store,
        kind=args.kind,
        section_ref=args.section,
        status=args.status,
        on=optional_on(args),
    )
    return {"assets": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.show_asset(store, args.asset, on=optional_on(args))


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.inspect_asset(
        store,
        args.actor,
        args.asset,
        inspector=args.inspector,
        silt_percent=args.silt_percent,
        condition=args.condition,
        findings=args.findings or "",
        on=optional_on(args),
    )


def _job_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.plan_job(
        store,
        args.actor,
        args.asset,
        kind=args.kind,
        planned_on=parse_date(args.planned_on),
        contractor=args.contractor or "",
        notes=args.notes or "",
    )


def _job_done(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.complete_job(
        store,
        args.actor,
        args.job,
        cost_cents=parse_money_cents(args.cost),
        silt_removed_percent=args.silt_removed_percent,
        on=optional_on(args),
    )


def _job_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.cancel_job(store, args.actor, args.job, reason=args.reason)


def _jobs(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = drainage.list_jobs(store, status=args.status, asset_ref=args.asset)
    return {"jobs": rows, "count": len(rows)}


def _flood_report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.report_flood(
        store,
        args.actor,
        severity=args.severity,
        water_depth_mm=args.water_depth_mm,
        line_closed_minutes=args.line_closed_minutes,
        asset_ref=args.asset,
        section_ref=args.section,
        cause=args.cause or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _flood_resolve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.resolve_flood(
        store, args.actor, args.flood, cause=args.cause, on=optional_on(args)
    )


def _floods(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = drainage.list_floods(store, status=args.status, severity=args.severity)
    return {"floods": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.drainage_due(
        store, on=optional_on(args), within_days=args.within_days
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return drainage.drainage_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("drainage", help="lineside drainage assets and floods")
    sub = cmd.add_subparsers(dest="drainage_command", required=True)

    asset = sub.add_parser("asset-add", help="register a drainage asset")
    asset.add_argument("code")
    asset.add_argument("--kind", choices=drainage.ASSET_KINDS, required=True)
    asset.add_argument("--milepost", required=True, help="kilometres, e.g. 3.25")
    asset.add_argument("--section")
    asset.add_argument("--station")
    asset.add_argument("--diameter-mm", type=int)
    asset.add_argument("--length-m", type=int)
    asset.add_argument("--material", choices=drainage.ASSET_MATERIALS, default="brick")
    asset.add_argument("--condition", type=int, default=2)
    asset.add_argument("--notes")
    asset.set_defaults(handler=_asset_add)

    status = sub.add_parser("asset-status", help="retire or reactivate an asset")
    status.add_argument("asset")
    status.add_argument(
        "--status", choices=tuple(drainage.ASSET_STATUSES), required=True
    )
    status.set_defaults(handler=_asset_status)

    assets = sub.add_parser("assets", help="the drainage asset register")
    assets.add_argument("--kind", choices=drainage.ASSET_KINDS)
    assets.add_argument("--section")
    assets.add_argument("--status", choices=tuple(drainage.ASSET_STATUSES))
    assets.add_argument("--on")
    assets.set_defaults(handler=_assets)

    show = sub.add_parser("show", help="one asset with inspections and jobs")
    show.add_argument("asset")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    inspect = sub.add_parser("inspect", help="record an inspection")
    inspect.add_argument("asset")
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--silt-percent", type=int, required=True)
    inspect.add_argument("--condition", type=int, required=True)
    inspect.add_argument("--findings")
    inspect.add_argument("--on")
    inspect.set_defaults(handler=_inspect)

    plan = sub.add_parser("job-plan", help="plan clearance or repair work")
    plan.add_argument("asset")
    plan.add_argument("--kind", choices=drainage.JOB_KINDS, required=True)
    plan.add_argument("--planned-on", required=True)
    plan.add_argument("--contractor")
    plan.add_argument("--notes")
    plan.set_defaults(handler=_job_plan)

    done = sub.add_parser("job-done", help="complete planned work")
    done.add_argument("job")
    done.add_argument("--cost", required=True)
    done.add_argument("--silt-removed-percent", type=int)
    done.add_argument("--on")
    done.set_defaults(handler=_job_done)

    cancel = sub.add_parser("job-cancel", help="cancel planned work")
    cancel.add_argument("job")
    cancel.add_argument("--reason", required=True)
    cancel.set_defaults(handler=_job_cancel)

    jobs = sub.add_parser("jobs", help="clearance and repair jobs")
    jobs.add_argument("--status", choices=tuple(drainage.JOB_STATUSES))
    jobs.add_argument("--asset")
    jobs.set_defaults(handler=_jobs)

    flood = sub.add_parser("flood-report", help="report a flood event")
    flood.add_argument("--severity", choices=drainage.FLOOD_SEVERITIES, required=True)
    flood.add_argument("--water-depth-mm", type=int, required=True)
    flood.add_argument("--line-closed-minutes", type=int, default=0)
    flood.add_argument("--asset")
    flood.add_argument("--section")
    flood.add_argument("--cause")
    flood.add_argument("--notes")
    flood.add_argument("--on")
    flood.set_defaults(handler=_flood_report)

    resolve = sub.add_parser("flood-resolve", help="resolve a flood with its cause")
    resolve.add_argument("flood")
    resolve.add_argument("--cause", required=True)
    resolve.add_argument("--on")
    resolve.set_defaults(handler=_flood_resolve)

    floods = sub.add_parser("floods", help="the flood log")
    floods.add_argument("--status", choices=("open", "resolved"))
    floods.add_argument("--severity", choices=drainage.FLOOD_SEVERITIES)
    floods.set_defaults(handler=_floods)

    due = sub.add_parser("due", help="overdue inspections and urgent assets")
    due.add_argument("--on")
    due.add_argument("--within-days", type=int, default=90)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="condition, spend and flood totals")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
