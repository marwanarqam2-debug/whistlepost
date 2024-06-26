"""CLI handlers for the heritage archive and artefacts."""

from __future__ import annotations

import argparse
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any

from . import archives
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _tenths(text: str) -> int:
    """Parse a temperature like 18.5 into tenths of a degree."""
    try:
        value = Decimal(text.strip()) * 10
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid temperature: {text!r}") from exc
    if value != value.to_integral_value():
        raise ValidationError(f"temperature is finer than 0.1C: {text!r}")
    return int(value)


def _location_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.add_location(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        building=args.building,
        room=args.room or "",
        station_ref=args.station,
        env_class=args.env_class or "standard",
        capacity_items=args.capacity,
        temp_min_tenths_c=_tenths(args.temp_min) if args.temp_min else None,
        temp_max_tenths_c=_tenths(args.temp_max) if args.temp_max else None,
        humidity_min_pct=args.humidity_min,
        humidity_max_pct=args.humidity_max,
        on=optional_on(args),
    )


def _location_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.set_location_status(
        store,
        args.actor,
        args.location,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _location_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = archives.list_locations(
        store,
        status=args.status,
        env_class=args.env_class,
        station_ref=args.station,
        on=optional_on(args),
    )
    return {"locations": rows, "count": len(rows)}


def _location_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.show_location(store, args.location, on=optional_on(args))


def _reading_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.record_reading(
        store,
        args.actor,
        args.location,
        taken_on=(
            parse_date(args.taken_on)
            if args.taken_on
            else optional_on(args) or date.today()
        ),
        temp_tenths_c=_tenths(args.temperature),
        humidity_pct=args.humidity,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _reading_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = archives.list_readings(
        store,
        location_ref=args.location,
        excursions_only=bool(args.excursions_only),
        from_on=parse_date(args.from_on) if args.from_on else None,
        to_on=parse_date(args.to_on) if args.to_on else None,
        on=optional_on(args),
    )
    return {"readings": rows, "count": len(rows)}


def _item_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.accession_item(
        store,
        args.actor,
        title=args.title,
        category=args.category,
        location_ref=args.location,
        condition=args.condition or "good",
        valuation_cents=parse_money_cents(args.valuation) if args.valuation else 0,
        donor_name=args.donor_name or "",
        donor_customer_ref=args.donor,
        provenance=args.provenance or "",
        acquired_on=parse_date(args.acquired_on) if args.acquired_on else None,
        on=optional_on(args),
    )


def _item_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.set_item_status(
        store,
        args.actor,
        args.item,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _item_move(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.move_item(
        store,
        args.actor,
        args.item,
        location_ref=args.to,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _item_revalue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.revalue_item(
        store,
        args.actor,
        args.item,
        valuation_cents=parse_money_cents(args.valuation),
        reason=args.reason,
        on=optional_on(args),
    )


def _item_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = archives.list_items(
        store,
        status=args.status,
        category=args.category,
        condition=args.condition,
        location_ref=args.location,
        on=optional_on(args),
    )
    return {"items": rows, "count": len(rows)}


def _item_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.show_item(store, args.item, on=optional_on(args))


def _treatment_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.plan_treatment(
        store,
        args.actor,
        args.item,
        conservator_ref=args.conservator,
        title=args.title,
        planned_on=parse_date(args.planned_on),
        estimated_cents=parse_money_cents(args.estimate) if args.estimate else 0,
        method=args.method or "",
        on=optional_on(args),
    )


def _treatment_assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.assign_conservator(
        store,
        args.actor,
        args.treatment,
        conservator_ref=args.conservator,
        on=optional_on(args),
    )


def _treatment_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.start_treatment(
        store, args.actor, args.treatment, on=optional_on(args)
    )


def _treatment_cost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.record_treatment_cost(
        store,
        args.actor,
        args.treatment,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount),
        reference=args.reference or "",
        on=optional_on(args),
    )


def _treatment_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.complete_treatment(
        store,
        args.actor,
        args.treatment,
        condition_after=args.condition_after,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _treatment_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.cancel_treatment(
        store,
        args.actor,
        args.treatment,
        reason=args.reason,
        on=optional_on(args),
    )


def _treatment_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = archives.list_treatments(
        store,
        status=args.status,
        item_ref=args.item,
        conservator_ref=args.conservator,
    )
    return {"treatments": rows, "count": len(rows)}


def _treatment_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.show_treatment(store, args.treatment)


def _loan_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.create_loan(
        store,
        args.actor,
        borrower_name=args.borrower_name,
        starts_on=parse_date(args.starts_on),
        ends_on=parse_date(args.ends_on),
        insurance_cover_cents=(parse_money_cents(args.cover) if args.cover else 0),
        borrower_customer_ref=args.borrower,
        purpose=args.purpose or "",
        on=optional_on(args),
    )


def _loan_line_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.add_loan_line(
        store, args.actor, args.loan, item_ref=args.item, on=optional_on(args)
    )


def _loan_line_remove(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.remove_loan_line(
        store, args.actor, args.loan, item_ref=args.item, on=optional_on(args)
    )


def _loan_cover(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.set_loan_cover(
        store,
        args.actor,
        args.loan,
        insurance_cover_cents=parse_money_cents(args.cover),
        on=optional_on(args),
    )


def _loan_agree(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.agree_loan(store, args.actor, args.loan, on=optional_on(args))


def _loan_check_out(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.check_out_line(
        store,
        args.actor,
        args.loan,
        item_ref=args.item,
        condition_out=args.condition,
        on=optional_on(args),
    )


def _loan_dispatch(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.dispatch_loan(store, args.actor, args.loan, on=optional_on(args))


def _loan_extend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.extend_loan(
        store,
        args.actor,
        args.loan,
        new_ends_on=parse_date(args.to),
        reason=args.reason,
        on=optional_on(args),
    )


def _loan_return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.return_line(
        store,
        args.actor,
        args.loan,
        item_ref=args.item,
        condition_in=args.condition,
        damaged=bool(args.damaged),
        damage_notes=args.damage_notes or "",
        on=optional_on(args),
    )


def _loan_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.cancel_loan(
        store, args.actor, args.loan, reason=args.reason, on=optional_on(args)
    )


def _loan_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = archives.list_loans(
        store,
        status=args.status,
        borrower_customer_ref=args.borrower,
        overdue_only=bool(args.overdue_only),
        on=optional_on(args),
    )
    return {"loans": rows, "count": len(rows)}


def _loan_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.show_loan(store, args.loan, on=optional_on(args))


def _digitise_plan(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.plan_digitisation(
        store,
        args.actor,
        args.item,
        file_format=args.file_format,
        planned_on=parse_date(args.planned_on),
        resolution_dpi=args.resolution_dpi,
        rights_status=args.rights or "unknown",
        on=optional_on(args),
    )


def _digitise_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.start_digitisation(
        store, args.actor, args.job, on=optional_on(args)
    )


def _digitise_complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.complete_digitisation(
        store,
        args.actor,
        args.job,
        checksum=args.checksum,
        rights_status=args.rights,
        on=optional_on(args),
    )


def _digitise_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.cancel_digitisation(
        store, args.actor, args.job, reason=args.reason, on=optional_on(args)
    )


def _digitise_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = archives.list_digitisation(store, status=args.status, item_ref=args.item)
    return {"digitisation": rows, "count": len(rows)}


def _deaccession_propose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.propose_deaccession(
        store,
        args.actor,
        args.item,
        reason=args.reason,
        method=args.method,
        on=optional_on(args),
    )


def _deaccession_approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.approve_deaccession(
        store,
        args.actor,
        args.proposal,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _deaccession_reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.reject_deaccession(
        store,
        args.actor,
        args.proposal,
        reason=args.reason,
        on=optional_on(args),
    )


def _deaccession_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = archives.list_deaccessions(store, status=args.status, item_ref=args.item)
    return {"deaccessions": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return archives.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "archives", help="heritage archive, artefacts, loans and conservation"
    )
    sub = cmd.add_subparsers(dest="archives_command", required=True)

    add = sub.add_parser("location-add", help="add a storage location")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--building", required=True)
    add.add_argument("--room")
    add.add_argument("--station", help="station the building sits at")
    add.add_argument(
        "--env-class", help="controlled, standard, uncontrolled or cold_store"
    )
    add.add_argument("--capacity", type=int, required=True, help="capacity in items")
    add.add_argument("--temp-min", help="e.g. 16.0")
    add.add_argument("--temp-max", help="e.g. 21.0")
    add.add_argument("--humidity-min", type=int)
    add.add_argument("--humidity-max", type=int)
    add.add_argument("--on")
    add.set_defaults(handler=_location_add)

    status = sub.add_parser("location-status", help="retire or revive a location")
    status.add_argument("location")
    status.add_argument("status", help="active or retired")
    status.add_argument("--reason")
    status.add_argument("--on")
    status.set_defaults(handler=_location_status)

    listing = sub.add_parser("location-list", help="list storage locations")
    listing.add_argument("--status")
    listing.add_argument("--env-class")
    listing.add_argument("--station")
    listing.add_argument("--on")
    listing.set_defaults(handler=_location_list)

    show = sub.add_parser("location-show", help="show a location, items, readings")
    show.add_argument("location")
    show.add_argument("--on")
    show.set_defaults(handler=_location_show)

    reading = sub.add_parser("reading-add", help="record temperature/humidity")
    reading.add_argument("location")
    reading.add_argument("--temperature", required=True, help="e.g. 18.5")
    reading.add_argument("--humidity", type=int, required=True, help="percent")
    reading.add_argument("--taken-on")
    reading.add_argument("--notes")
    reading.add_argument("--on")
    reading.set_defaults(handler=_reading_add)

    readings = sub.add_parser("reading-list", help="list environmental readings")
    readings.add_argument("--location")
    readings.add_argument("--excursions-only", action="store_true")
    readings.add_argument("--from", dest="from_on")
    readings.add_argument("--to", dest="to_on")
    readings.add_argument("--on")
    readings.set_defaults(handler=_reading_list)

    item = sub.add_parser("item-add", help="accession an artefact")
    item.add_argument("title")
    item.add_argument(
        "--category",
        required=True,
        help="document, photo, object, textile, artwork or audio",
    )
    item.add_argument("--location", required=True)
    item.add_argument("--condition", help="excellent, good, fair, poor or fragile")
    item.add_argument("--valuation", help="e.g. 250.00")
    item.add_argument("--donor", help="donor customer code")
    item.add_argument("--donor-name")
    item.add_argument("--provenance")
    item.add_argument("--acquired-on")
    item.add_argument("--on")
    item.set_defaults(handler=_item_add)

    istatus = sub.add_parser("item-status", help="catalogue, display or withdraw")
    istatus.add_argument("item")
    istatus.add_argument("status", help="catalogued, on_display or withdrawn")
    istatus.add_argument("--reason")
    istatus.add_argument("--on")
    istatus.set_defaults(handler=_item_status)

    move = sub.add_parser("item-move", help="move an item to another location")
    move.add_argument("item")
    move.add_argument("--to", required=True, help="destination location")
    move.add_argument("--reason")
    move.add_argument("--on")
    move.set_defaults(handler=_item_move)

    revalue = sub.add_parser("item-revalue", help="revalue an item")
    revalue.add_argument("item")
    revalue.add_argument("--valuation", required=True, help="e.g. 300.00")
    revalue.add_argument("--reason", required=True)
    revalue.add_argument("--on")
    revalue.set_defaults(handler=_item_revalue)

    ilist = sub.add_parser("item-list", help="list artefacts")
    ilist.add_argument("--status")
    ilist.add_argument("--category")
    ilist.add_argument("--condition")
    ilist.add_argument("--location")
    ilist.add_argument("--on")
    ilist.set_defaults(handler=_item_list)

    ishow = sub.add_parser("item-show", help="show an item and its history")
    ishow.add_argument("item")
    ishow.add_argument("--on")
    ishow.set_defaults(handler=_item_show)

    plan = sub.add_parser("treatment-plan", help="plan a conservation treatment")
    plan.add_argument("item")
    plan.add_argument("--conservator", required=True, help="person code")
    plan.add_argument("--title", required=True)
    plan.add_argument("--planned-on", required=True)
    plan.add_argument("--estimate", help="e.g. 400.00")
    plan.add_argument("--method")
    plan.add_argument("--on")
    plan.set_defaults(handler=_treatment_plan)

    assign = sub.add_parser("treatment-assign", help="name the conservator")
    assign.add_argument("treatment")
    assign.add_argument("--conservator", required=True)
    assign.add_argument("--on")
    assign.set_defaults(handler=_treatment_assign)

    start = sub.add_parser("treatment-start", help="start a treatment")
    start.add_argument("treatment")
    start.add_argument("--on")
    start.set_defaults(handler=_treatment_start)

    cost = sub.add_parser("treatment-cost", help="record a treatment cost")
    cost.add_argument("treatment")
    cost.add_argument("--kind", required=True, help="labour, materials or external")
    cost.add_argument("--amount", required=True, help="e.g. 120.00")
    cost.add_argument("--reference")
    cost.add_argument("--on")
    cost.set_defaults(handler=_treatment_cost)

    complete = sub.add_parser("treatment-complete", help="complete a treatment")
    complete.add_argument("treatment")
    complete.add_argument("--condition-after", required=True)
    complete.add_argument("--notes")
    complete.add_argument("--on")
    complete.set_defaults(handler=_treatment_complete)

    tcancel = sub.add_parser("treatment-cancel", help="cancel a treatment")
    tcancel.add_argument("treatment")
    tcancel.add_argument("--reason", required=True)
    tcancel.add_argument("--on")
    tcancel.set_defaults(handler=_treatment_cancel)

    tlist = sub.add_parser("treatment-list", help="list treatments")
    tlist.add_argument("--status")
    tlist.add_argument("--item")
    tlist.add_argument("--conservator")
    tlist.set_defaults(handler=_treatment_list)

    tshow = sub.add_parser("treatment-show", help="show a treatment and costs")
    tshow.add_argument("treatment")
    tshow.set_defaults(handler=_treatment_show)

    loan = sub.add_parser("loan-add", help="draft an outward loan")
    loan.add_argument("borrower_name")
    loan.add_argument("--starts-on", required=True)
    loan.add_argument("--ends-on", required=True)
    loan.add_argument("--cover", help="insurance cover, e.g. 5000.00")
    loan.add_argument("--borrower", help="borrower customer code")
    loan.add_argument("--purpose")
    loan.add_argument("--on")
    loan.set_defaults(handler=_loan_add)

    line_add = sub.add_parser("loan-line-add", help="reserve an item on a loan")
    line_add.add_argument("loan")
    line_add.add_argument("--item", required=True)
    line_add.add_argument("--on")
    line_add.set_defaults(handler=_loan_line_add)

    line_remove = sub.add_parser("loan-line-remove", help="unreserve an item")
    line_remove.add_argument("loan")
    line_remove.add_argument("--item", required=True)
    line_remove.add_argument("--on")
    line_remove.set_defaults(handler=_loan_line_remove)

    cover = sub.add_parser("loan-cover", help="set draft insurance cover")
    cover.add_argument("loan")
    cover.add_argument("--cover", required=True, help="e.g. 5000.00")
    cover.add_argument("--on")
    cover.set_defaults(handler=_loan_cover)

    agree = sub.add_parser("loan-agree", help="agree a loan (insurance gate)")
    agree.add_argument("loan")
    agree.add_argument("--on")
    agree.set_defaults(handler=_loan_agree)

    check_out = sub.add_parser("loan-check-out", help="condition-check an item out")
    check_out.add_argument("loan")
    check_out.add_argument("--item", required=True)
    check_out.add_argument("--condition", required=True)
    check_out.add_argument("--on")
    check_out.set_defaults(handler=_loan_check_out)

    dispatch = sub.add_parser("loan-dispatch", help="dispatch an agreed loan")
    dispatch.add_argument("loan")
    dispatch.add_argument("--on")
    dispatch.set_defaults(handler=_loan_dispatch)

    extend = sub.add_parser("loan-extend", help="extend a loan period")
    extend.add_argument("loan")
    extend.add_argument("--to", required=True, help="new end date")
    extend.add_argument("--reason", required=True)
    extend.add_argument("--on")
    extend.set_defaults(handler=_loan_extend)

    ret = sub.add_parser("loan-return", help="condition-check an item back in")
    ret.add_argument("loan")
    ret.add_argument("--item", required=True)
    ret.add_argument("--condition", required=True)
    ret.add_argument("--damaged", action="store_true")
    ret.add_argument("--damage-notes")
    ret.add_argument("--on")
    ret.set_defaults(handler=_loan_return)

    lcancel = sub.add_parser("loan-cancel", help="cancel a draft/agreed loan")
    lcancel.add_argument("loan")
    lcancel.add_argument("--reason", required=True)
    lcancel.add_argument("--on")
    lcancel.set_defaults(handler=_loan_cancel)

    llist = sub.add_parser("loan-list", help="list outward loans")
    llist.add_argument("--status")
    llist.add_argument("--borrower")
    llist.add_argument("--overdue-only", action="store_true")
    llist.add_argument("--on")
    llist.set_defaults(handler=_loan_list)

    lshow = sub.add_parser("loan-show", help="show a loan and its lines")
    lshow.add_argument("loan")
    lshow.add_argument("--on")
    lshow.set_defaults(handler=_loan_show)

    dplan = sub.add_parser("digitise-plan", help="plan a digitisation job")
    dplan.add_argument("item")
    dplan.add_argument(
        "--format",
        dest="file_format",
        required=True,
        help="tiff, jpeg, pdf, wav or mp4",
    )
    dplan.add_argument("--planned-on", required=True)
    dplan.add_argument("--resolution-dpi", type=int)
    dplan.add_argument("--rights", help="cleared, restricted, unknown or orphan")
    dplan.add_argument("--on")
    dplan.set_defaults(handler=_digitise_plan)

    dstart = sub.add_parser("digitise-start", help="start a digitisation job")
    dstart.add_argument("job")
    dstart.add_argument("--on")
    dstart.set_defaults(handler=_digitise_start)

    dcomplete = sub.add_parser("digitise-complete", help="complete digitisation")
    dcomplete.add_argument("job")
    dcomplete.add_argument("--checksum", required=True, help="32-64 hex chars")
    dcomplete.add_argument("--rights")
    dcomplete.add_argument("--on")
    dcomplete.set_defaults(handler=_digitise_complete)

    dcancel = sub.add_parser("digitise-cancel", help="cancel a digitisation job")
    dcancel.add_argument("job")
    dcancel.add_argument("--reason", required=True)
    dcancel.add_argument("--on")
    dcancel.set_defaults(handler=_digitise_cancel)

    dlist = sub.add_parser("digitise-list", help="list digitisation jobs")
    dlist.add_argument("--status")
    dlist.add_argument("--item")
    dlist.set_defaults(handler=_digitise_list)

    propose = sub.add_parser("deaccession-propose", help="propose deaccession")
    propose.add_argument("item")
    propose.add_argument("--reason", required=True)
    propose.add_argument(
        "--method",
        required=True,
        help="transfer, sale, destruction or return_to_donor",
    )
    propose.add_argument("--on")
    propose.set_defaults(handler=_deaccession_propose)

    approve = sub.add_parser("deaccession-approve", help="approve deaccession")
    approve.add_argument("proposal")
    approve.add_argument("--reason")
    approve.add_argument("--on")
    approve.set_defaults(handler=_deaccession_approve)

    reject = sub.add_parser("deaccession-reject", help="reject deaccession")
    reject.add_argument("proposal")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    reject.set_defaults(handler=_deaccession_reject)

    delist = sub.add_parser("deaccession-list", help="list deaccession proposals")
    delist.add_argument("--status")
    delist.add_argument("--item")
    delist.set_defaults(handler=_deaccession_list)

    due = sub.add_parser("due", help="overdue loans, conservation and excursions")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="collection, insurance and coverage")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
