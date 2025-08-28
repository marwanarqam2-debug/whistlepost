"""CLI handlers for on-train data/event recorders."""

from __future__ import annotations

import argparse
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from . import recorders
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _at(args: argparse.Namespace) -> datetime | None:
    value = getattr(args, "at", None)
    return recorders.parse_moment(value) if value else None


def _moment_arg(value: str) -> datetime:
    return recorders.parse_moment(value)


def _tenths(text: str | None, what: str) -> int | None:
    """Parse a one-decimal measure ('42.5') into integer tenths."""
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


def _signed_tenths(text: str | None, what: str) -> int:
    value = _tenths(text, what)
    return value if value is not None else 0


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.register_unit(
        store,
        args.actor,
        serial=args.serial,
        recorder_type=args.type,
        calibration_due_on=parse_date(args.calibration_due),
        memory_capacity_mb=args.capacity_mb,
        download_interval_days=args.download_interval_days,
        channels=args.channels,
        manufacturer=args.manufacturer or "",
        model=args.model or "",
        firmware=args.firmware or "",
        acquired_on=parse_date(args.acquired) if args.acquired else None,
        notes=args.notes or "",
        at=_at(args),
    )


def _fit(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.fit_unit(
        store,
        args.actor,
        args.unit,
        locomotive_ref=args.locomotive,
        by_ref=args.by,
        at=_at(args),
    )


def _remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.remove_unit(
        store,
        args.actor,
        args.unit,
        by_ref=args.by,
        reason=args.reason,
        at=_at(args),
    )


def _fault(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.mark_faulty(
        store,
        args.actor,
        args.unit,
        description=args.description,
        by_ref=args.by,
        at=_at(args),
    )


def _quarantine(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.quarantine_unit(
        store,
        args.actor,
        args.unit,
        reason=args.reason,
        by_ref=args.by,
        at=_at(args),
    )


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.withdraw_unit(
        store,
        args.actor,
        args.unit,
        reason=args.reason,
        by_ref=args.by,
        at=_at(args),
    )


def _calibrate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    reference = _tenths(args.reference_speed, "reference speed km/h")
    return recorders.calibrate(
        store,
        args.actor,
        args.unit,
        by_ref=args.by,
        measured_error_tenths_kmh=_signed_tenths(args.error, "measured error km/h"),
        claimed_result=args.result,
        reference_speed_tenths_kmh=reference if reference is not None else 400,
        interval_months=args.interval_months,
        cost_cents=parse_money_cents(args.cost) if args.cost else 0,
        notes=args.notes or "",
        at=_at(args),
    )


def _calibrations(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = recorders.list_calibrations(store, unit_ref=args.unit, result=args.result)
    return {"calibrations": rows, "count": len(rows)}


def _download(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.record_download(
        store,
        args.actor,
        args.unit,
        by_ref=args.by,
        period_start=_moment_arg(args.period_start),
        period_end=_moment_arg(args.period_end),
        file_name=args.file,
        checksum_sha256=args.checksum,
        size_bytes=args.size_bytes,
        gap_count=args.gaps or 0,
        gap_minutes=args.gap_minutes or 0,
        retention_days=args.retention_days,
        notes=args.notes or "",
        at=_at(args),
    )


def _verify(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.verify_download(
        store,
        args.actor,
        args.download,
        checksum_sha256=args.checksum,
        by_ref=args.by,
        at=_at(args),
    )


def _analyse(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.analyse_download(
        store, args.actor, args.download, by_ref=args.by, at=_at(args)
    )


def _quarantine_download(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.quarantine_download(
        store,
        args.actor,
        args.download,
        reason=args.reason,
        by_ref=args.by,
        at=_at(args),
    )


def _archive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.archive_download(
        store,
        args.actor,
        args.download,
        archive_ref=args.archive_ref,
        by_ref=args.by,
        at=_at(args),
    )


def _downloads(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = recorders.list_downloads(
        store,
        unit_ref=args.unit,
        locomotive_ref=args.locomotive,
        status=args.status,
        on=optional_on(args),
    )
    return {"downloads": rows, "count": len(rows)}


def _download_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.show_download(store, args.download)


def _event(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.record_event(
        store,
        args.actor,
        args.download,
        kind=args.kind,
        severity=args.severity,
        description=args.description,
        extracted_by_ref=args.by,
        occurred_at=_moment_arg(args.occurred),
        section_ref=args.section,
        station_ref=args.station,
        service_ref=args.service,
        service_date=parse_date(args.service_date) if args.service_date else None,
        driver_ref=args.driver,
        speed_tenths_kmh=_tenths(args.speed, "speed km/h"),
        deceleration_tenths=_tenths(args.deceleration, "deceleration m/s^2"),
        overrun_m=args.overrun_m,
        gap_minutes=args.gap_minutes,
        raise_incident=args.raise_incident,
        at=_at(args),
    )


def _review(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.review_event(
        store,
        args.actor,
        args.event,
        by_ref=args.by,
        notes=args.notes,
        at=_at(args),
    )


def _escalate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.escalate_event(
        store,
        args.actor,
        args.event,
        severity=args.severity,
        reason=args.reason,
        by_ref=args.by,
        at=_at(args),
    )


def _action(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.action_event(
        store,
        args.actor,
        args.event,
        action=args.action,
        owner_ref=args.owner,
        due_on=parse_date(args.due),
        by_ref=args.by,
        at=_at(args),
    )


def _close_event(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.close_event(
        store,
        args.actor,
        args.event,
        closure=args.closure,
        by_ref=args.by,
        at=_at(args),
    )


def _link_incident(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.link_incident(
        store,
        args.actor,
        args.event,
        incident_ref=args.incident,
        by_ref=args.by,
        at=_at(args),
    )


def _raise_defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.raise_event_defect(
        store, args.actor, args.event, by_ref=args.by, at=_at(args)
    )


def _link_defect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.link_defect(
        store,
        args.actor,
        args.event,
        defect_id=args.defect,
        by_ref=args.by,
        at=_at(args),
    )


def _events(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = recorders.list_events(
        store,
        status=args.status,
        kind=args.kind,
        severity=args.severity,
        locomotive_ref=args.locomotive,
        driver_ref=args.driver,
        download_ref=args.download,
        on=optional_on(args),
    )
    return {"events": rows, "count": len(rows)}


def _event_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.show_event(store, args.event)


def _log(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.log_note(
        store,
        args.actor,
        args.unit,
        summary=args.summary,
        by_ref=args.by,
        at=_at(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = recorders.list_units(
        store,
        status=args.status,
        locomotive_ref=args.locomotive,
        on=optional_on(args),
    )
    return {"recorder_units": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.show_unit(store, args.unit, on=optional_on(args))


def _compliance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.compliance(store, args.unit, on=optional_on(args))


def _locomotive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.locomotive_recorder(store, args.locomotive, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    if args.locomotive:
        return recorders.locomotive_recorder(
            store, args.locomotive, on=optional_on(args)
        )
    return recorders.due_list(store, on=optional_on(args))


def _league(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.overspeed_league(
        store,
        since=parse_date(args.since) if args.since else None,
        until=parse_date(args.until) if args.until else None,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recorders.report(store, on=optional_on(args))


def _by_at(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--by", required=True, help="person code")
    parser.add_argument("--at", help="YYYY-MM-DDTHH:MM")


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("recorder", help="on-train data/event recorders")
    sub = cmd.add_subparsers(dest="recorder_command", required=True)

    add = sub.add_parser("add", help="register a recorder unit as a spare")
    add.add_argument("serial")
    add.add_argument("--type", choices=recorders.RECORDER_TYPES, default="otmr")
    add.add_argument("--calibration-due", required=True, help="calibration due date")
    add.add_argument("--capacity-mb", type=int, default=512)
    add.add_argument(
        "--download-interval-days",
        type=int,
        default=recorders.DEFAULT_DOWNLOAD_INTERVAL_DAYS,
    )
    add.add_argument("--channels", type=int, default=16)
    add.add_argument("--manufacturer")
    add.add_argument("--model")
    add.add_argument("--firmware")
    add.add_argument("--acquired", help="acquired date")
    add.add_argument("--notes")
    add.add_argument("--at", help="YYYY-MM-DDTHH:MM")
    add.set_defaults(handler=_add)

    fit = sub.add_parser("fit", help="fit a spare unit to a locomotive")
    fit.add_argument("unit", help="unit code or serial")
    fit.add_argument("--locomotive", required=True)
    _by_at(fit)
    fit.set_defaults(handler=_fit)

    remove = sub.add_parser("remove", help="remove a unit (download first)")
    remove.add_argument("unit")
    remove.add_argument("--reason", required=True)
    _by_at(remove)
    remove.set_defaults(handler=_remove)

    fault = sub.add_parser("fault", help="report a unit fault")
    fault.add_argument("unit")
    fault.add_argument("--description", required=True)
    _by_at(fault)
    fault.set_defaults(handler=_fault)

    quarantine = sub.add_parser("quarantine", help="quarantine a unit")
    quarantine.add_argument("unit")
    quarantine.add_argument("--reason", required=True)
    _by_at(quarantine)
    quarantine.set_defaults(handler=_quarantine)

    withdraw = sub.add_parser("withdraw", help="withdraw a unit for good")
    withdraw.add_argument("unit")
    withdraw.add_argument("--reason", required=True)
    _by_at(withdraw)
    withdraw.set_defaults(handler=_withdraw)

    calibrate = sub.add_parser("calibrate", help="calibration exam")
    calibrate.add_argument("unit")
    calibrate.add_argument(
        "--error",
        required=True,
        help="measured speed error km/h, signed, e.g. +0.3",
    )
    calibrate.add_argument("--result", choices=("pass", "fail"), default="pass")
    calibrate.add_argument(
        "--reference-speed", help="reference speed km/h (default 40.0)"
    )
    calibrate.add_argument(
        "--interval-months",
        type=int,
        default=recorders.DEFAULT_CALIBRATION_MONTHS,
    )
    calibrate.add_argument("--cost", help="exam cost, e.g. 120.00")
    calibrate.add_argument("--notes")
    _by_at(calibrate)
    calibrate.set_defaults(handler=_calibrate)

    calibrations = sub.add_parser("calibrations", help="list calibration exams")
    calibrations.add_argument("--unit")
    calibrations.add_argument("--result", choices=("pass", "fail"))
    calibrations.set_defaults(handler=_calibrations)

    download = sub.add_parser("download", help="record a download off a unit")
    download.add_argument("unit")
    download.add_argument("--period-start", required=True, help="YYYY-MM-DDTHH:MM")
    download.add_argument("--period-end", required=True, help="YYYY-MM-DDTHH:MM")
    download.add_argument("--file", required=True, help="file name")
    download.add_argument("--checksum", required=True, help="SHA-256 hex")
    download.add_argument("--size-bytes", type=int, required=True)
    download.add_argument("--gaps", type=int, help="gaps in the recording")
    download.add_argument("--gap-minutes", type=int)
    download.add_argument(
        "--retention-days",
        type=int,
        default=recorders.DEFAULT_RETENTION_DAYS,
    )
    download.add_argument("--notes")
    _by_at(download)
    download.set_defaults(handler=_download)

    verify = sub.add_parser("verify", help="verify a download checksum")
    verify.add_argument("download")
    verify.add_argument("--checksum", required=True, help="SHA-256 hex")
    _by_at(verify)
    verify.set_defaults(handler=_verify)

    analyse = sub.add_parser("analyse", help="mark a download analysed")
    analyse.add_argument("download")
    _by_at(analyse)
    analyse.set_defaults(handler=_analyse)

    quarantine_dl = sub.add_parser("quarantine-download", help="quarantine a download")
    quarantine_dl.add_argument("download")
    quarantine_dl.add_argument("--reason", required=True)
    _by_at(quarantine_dl)
    quarantine_dl.set_defaults(handler=_quarantine_download)

    archive = sub.add_parser("archive", help="archive an analysed download")
    archive.add_argument("download")
    archive.add_argument("--archive-ref", required=True)
    _by_at(archive)
    archive.set_defaults(handler=_archive)

    downloads = sub.add_parser("downloads", help="list downloads")
    downloads.add_argument("--unit")
    downloads.add_argument("--locomotive")
    downloads.add_argument("--status", choices=tuple(recorders.DOWNLOAD_STATUSES))
    downloads.add_argument("--on", help="downloaded date")
    downloads.set_defaults(handler=_downloads)

    download_show = sub.add_parser("download-show", help="show one download")
    download_show.add_argument("download")
    download_show.set_defaults(handler=_download_show)

    event = sub.add_parser("event", help="extract an event from a download")
    event.add_argument("download")
    event.add_argument("--kind", choices=recorders.EVENT_KINDS, required=True)
    event.add_argument("--severity", choices=recorders.SEVERITIES, required=True)
    event.add_argument("--description", required=True)
    event.add_argument("--occurred", required=True, help="YYYY-MM-DDTHH:MM")
    event.add_argument("--section")
    event.add_argument("--station")
    event.add_argument("--service", help="service code")
    event.add_argument("--service-date", help="pick the service's date")
    event.add_argument("--driver", help="driver person code")
    event.add_argument("--speed", help="recorded speed km/h, e.g. 42.5")
    event.add_argument("--deceleration", help="harsh braking deceleration m/s^2")
    event.add_argument("--overrun-m", type=int, help="station overrun metres")
    event.add_argument("--gap-minutes", type=int, help="data gap minutes")
    event.add_argument(
        "--raise-incident",
        action="store_true",
        help="also raise an incident (critical always does)",
    )
    _by_at(event)
    event.set_defaults(handler=_event)

    review = sub.add_parser("review", help="review an event")
    review.add_argument("event")
    review.add_argument("--notes", required=True)
    _by_at(review)
    review.set_defaults(handler=_review)

    escalate = sub.add_parser("escalate", help="raise an event's severity")
    escalate.add_argument("event")
    escalate.add_argument("--severity", choices=recorders.SEVERITIES, required=True)
    escalate.add_argument("--reason", required=True)
    _by_at(escalate)
    escalate.set_defaults(handler=_escalate)

    action = sub.add_parser("action", help="give an event an owned action")
    action.add_argument("event")
    action.add_argument("--action", required=True)
    action.add_argument("--owner", required=True, help="person code")
    action.add_argument("--due", required=True, help="due date")
    _by_at(action)
    action.set_defaults(handler=_action)

    close_event = sub.add_parser("close-event", help="close an event")
    close_event.add_argument("event")
    close_event.add_argument("--closure", required=True)
    _by_at(close_event)
    close_event.set_defaults(handler=_close_event)

    link_incident = sub.add_parser("link-incident", help="link an event to an incident")
    link_incident.add_argument("event")
    link_incident.add_argument("--incident", required=True)
    _by_at(link_incident)
    link_incident.set_defaults(handler=_link_incident)

    raise_defect = sub.add_parser("raise-defect", help="raise a defect from an event")
    raise_defect.add_argument("event")
    _by_at(raise_defect)
    raise_defect.set_defaults(handler=_raise_defect)

    link_defect = sub.add_parser(
        "link-defect", help="link an event to an existing defect"
    )
    link_defect.add_argument("event")
    link_defect.add_argument("--defect", type=int, required=True)
    _by_at(link_defect)
    link_defect.set_defaults(handler=_link_defect)

    events = sub.add_parser("events", help="list recorder events")
    events.add_argument("--status", choices=tuple(recorders.EVENT_STATUSES))
    events.add_argument("--kind", choices=recorders.EVENT_KINDS)
    events.add_argument("--severity", choices=recorders.SEVERITIES)
    events.add_argument("--locomotive")
    events.add_argument("--driver")
    events.add_argument("--download")
    events.add_argument("--on", help="occurred date")
    events.set_defaults(handler=_events)

    event_show = sub.add_parser("event-show", help="show one event")
    event_show.add_argument("event")
    event_show.set_defaults(handler=_event_show)

    log = sub.add_parser("log", help="add a note to a unit's log")
    log.add_argument("unit")
    log.add_argument("--summary", required=True)
    log.add_argument("--by", help="person code")
    log.add_argument("--at", help="YYYY-MM-DDTHH:MM")
    log.set_defaults(handler=_log)

    listing = sub.add_parser("list", help="list recorder units")
    listing.add_argument("--status", choices=tuple(recorders.UNIT_STATUSES))
    listing.add_argument("--locomotive")
    listing.add_argument("--on", help="as-of date")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show one unit in full")
    show.add_argument("unit")
    show.add_argument("--on", help="as-of date")
    show.set_defaults(handler=_show)

    compliance = sub.add_parser("compliance", help="unit compliance check")
    compliance.add_argument("unit")
    compliance.add_argument("--on", help="as-of date")
    compliance.set_defaults(handler=_compliance)

    locomotive = sub.add_parser("locomotive", help="recorder answer for one locomotive")
    locomotive.add_argument("locomotive")
    locomotive.add_argument("--on", help="as-of date")
    locomotive.set_defaults(handler=_locomotive)

    due = sub.add_parser("due", help="fleet due list, or one locomotive")
    due.add_argument("--locomotive", help="answer for this locomotive only")
    due.add_argument("--on", help="as-of date")
    due.set_defaults(handler=_due)

    league = sub.add_parser("league", help="overspeed league tables")
    league.add_argument("--since", help="occurred on/after date")
    league.add_argument("--until", help="occurred on/before date")
    league.set_defaults(handler=_league)

    report = sub.add_parser("report", help="recorder fleet summary")
    report.add_argument("--on", help="as-of date")
    report.set_defaults(handler=_report)
