"""CLI handlers for lineside ecology and protected species."""

from __future__ import annotations

import argparse
from typing import Any

from . import ecology
from .errors import FitnessError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _site_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.add_site(
        store,
        args.actor,
        name=args.name,
        habitat_type=args.habitat,
        area_sqm=args.area_sqm,
        station_ref=args.station,
        section_ref=args.section,
        condition_score=args.condition,
        management_review_on=parse_date(args.review_on) if args.review_on else None,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _site_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.set_site_status(
        store,
        args.actor,
        args.site,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _site_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ecology.list_sites(
        store,
        habitat_type=args.habitat,
        status=args.status,
        station_ref=args.station,
        section_ref=args.section,
        on=optional_on(args),
    )
    return {"sites": rows, "count": len(rows)}


def _site_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.show_site(store, args.site, on=optional_on(args))


def _record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.record_species(
        store,
        args.actor,
        args.site,
        species_name=args.species,
        protected_class=args.protected_class,
        individual_count=args.count,
        observed_on=parse_date(args.observed_on),
        observer_ref=args.observer,
        evidence_kind=args.evidence or "sighting",
        breeding_evidence=bool(args.breeding),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _records(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ecology.list_records(
        store,
        site_ref=args.site,
        protected_class=args.protected_class,
        from_on=parse_date(args.from_on) if args.from_on else None,
        to_on=parse_date(args.to_on) if args.to_on else None,
    )
    return {"records": rows, "count": len(rows)}


def _licence_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.add_licence(
        store,
        args.actor,
        authority=args.authority,
        reference=args.reference,
        protected_class=args.protected_class,
        valid_from=parse_date(args.valid_from),
        valid_to=parse_date(args.valid_to),
        site_ref=args.site,
        conditions=args.conditions or "",
        fee_cents=parse_money_cents(args.fee) if args.fee else 0,
        on=optional_on(args),
    )


def _licence_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ecology.list_licences(
        store,
        protected_class=args.protected_class,
        site_ref=args.site,
        on=optional_on(args),
    )
    return {"licences": rows, "count": len(rows)}


def _licence_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.show_licence(store, args.licence, on=optional_on(args))


def _licence_revoke(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.revoke_licence(
        store, args.actor, args.licence, reason=args.reason, on=optional_on(args)
    )


def _mitigation_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.add_mitigation(
        store,
        args.actor,
        args.site,
        kind=args.kind,
        title=args.title,
        planned_on=parse_date(args.planned_on),
        estimated_cost_cents=parse_money_cents(args.estimated_cost),
        licence_ref=args.licence,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _mitigation_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ecology.list_mitigations(
        store,
        site_ref=args.site,
        status=args.status,
        kind=args.kind,
        on=optional_on(args),
    )
    return {"mitigations": rows, "count": len(rows)}


def _mitigation_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.show_mitigation(store, args.mitigation, on=optional_on(args))


def _mitigation_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.set_mitigation_status(
        store,
        args.actor,
        args.mitigation,
        args.status,
        actual_cost_cents=(
            parse_money_cents(args.actual_cost) if args.actual_cost else None
        ),
        reason=args.reason or "",
        on=optional_on(args),
    )


def _survey(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.record_survey(
        store,
        args.actor,
        args.site,
        condition_score=args.score,
        surveyed_on=parse_date(args.surveyed_on),
        surveyor_ref=args.surveyor,
        method=args.method or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _surveys(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ecology.list_surveys(store, args.site)
    return {"surveys": rows, "count": len(rows)}


def _invasive_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.add_invasive_stand(
        store,
        args.actor,
        args.site,
        invasive_species=args.species,
        area_sqm=args.area_sqm,
        discovered_on=parse_date(args.discovered_on),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _invasive_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ecology.list_stands(
        store,
        site_ref=args.site,
        invasive_species=args.species,
        status=args.status,
        on=optional_on(args),
    )
    return {"stands": rows, "count": len(rows)}


def _invasive_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.show_stand(store, args.stand, on=optional_on(args))


def _invasive_treatment(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.record_treatment(
        store,
        args.actor,
        args.stand,
        method=args.method,
        treated_on=parse_date(args.treated_on),
        cost_cents=parse_money_cents(args.cost),
        contractor=args.contractor or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _invasive_check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.record_invasive_check(
        store,
        args.actor,
        args.stand,
        checked_on=parse_date(args.checked_on),
        present=bool(args.present),
        area_sqm=args.area_sqm,
        checker_ref=args.checker,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _invasive_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.set_stand_status(
        store,
        args.actor,
        args.stand,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _works_check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    result = ecology.works_clearance(
        store,
        args.site,
        starts_on=parse_date(args.from_on),
        ends_on=parse_date(args.to_on),
        works_kind=args.kind or "groundworks",
    )
    if not result["cleared"]:
        # A negative answer about valid input: exit 1, like every
        # other typed conflict, with each blocker named.
        reasons = "; ".join(str(b["reason"]) for b in result["blockers"])
        raise FitnessError(
            f"{args.kind or 'groundworks'} at {result['site']}"
            f" {result['starts_on']} to {result['ends_on']}"
            f" is not cleared: {reasons}"
        )
    return result


def _restrictions(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ecology.restrictions_on(store, on=optional_on(args))
    return {"restrictions": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ecology.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "ecology", help="habitat sites, protected species and licences"
    )
    sub = cmd.add_subparsers(dest="ecology_command", required=True)

    site_add = sub.add_parser("site-add", help="add a habitat site")
    site_add.add_argument("name")
    site_add.add_argument(
        "--habitat",
        required=True,
        help="woodland, wetland, grassland, hedgerow, pond or embankment",
    )
    site_add.add_argument("--area-sqm", type=int, required=True)
    site_add.add_argument("--station", help="nearest station")
    site_add.add_argument("--section", help="section the site lies on")
    site_add.add_argument("--condition", type=int, help="condition score 0-100")
    site_add.add_argument("--review-on", help="management plan review date")
    site_add.add_argument("--notes")
    site_add.add_argument("--on")
    site_add.set_defaults(handler=_site_add)

    site_status = sub.add_parser("site-status", help="retire or revive a site")
    site_status.add_argument("site")
    site_status.add_argument("status", help="active or retired")
    site_status.add_argument("--reason")
    site_status.add_argument("--on")
    site_status.set_defaults(handler=_site_status)

    site_list = sub.add_parser("site-list", help="list habitat sites")
    site_list.add_argument("--habitat")
    site_list.add_argument("--status")
    site_list.add_argument("--station")
    site_list.add_argument("--section")
    site_list.add_argument("--on")
    site_list.set_defaults(handler=_site_list)

    site_show = sub.add_parser("site-show", help="show a site and its book")
    site_show.add_argument("site")
    site_show.add_argument("--on")
    site_show.set_defaults(handler=_site_show)

    record = sub.add_parser("record", help="record a species at a site")
    record.add_argument("site")
    record.add_argument("--species", required=True)
    record.add_argument(
        "--class",
        dest="protected_class",
        required=True,
        help="schedule1, bats, great_crested_newt, badger," " nesting_birds or none",
    )
    record.add_argument("--count", type=int, required=True)
    record.add_argument("--observed-on", required=True)
    record.add_argument("--observer", help="person code")
    record.add_argument(
        "--evidence",
        help="sighting, call, droppings, tracks, nest, roost, egg or photo",
    )
    record.add_argument("--breeding", action="store_true")
    record.add_argument("--notes")
    record.add_argument("--on")
    record.set_defaults(handler=_record)

    records = sub.add_parser("records", help="list species records")
    records.add_argument("--site")
    records.add_argument("--class", dest="protected_class")
    records.add_argument("--from", dest="from_on")
    records.add_argument("--to", dest="to_on")
    records.set_defaults(handler=_records)

    licence_add = sub.add_parser("licence-add", help="record an ecological licence")
    licence_add.add_argument("--authority", required=True)
    licence_add.add_argument("--reference", required=True)
    licence_add.add_argument("--class", dest="protected_class", required=True)
    licence_add.add_argument("--from", dest="valid_from", required=True)
    licence_add.add_argument("--to", dest="valid_to", required=True)
    licence_add.add_argument("--site", help="site covered; omit for line-wide")
    licence_add.add_argument("--conditions")
    licence_add.add_argument("--fee", help="application fee, e.g. 120.00")
    licence_add.add_argument("--on")
    licence_add.set_defaults(handler=_licence_add)

    licence_list = sub.add_parser("licence-list", help="list licences")
    licence_list.add_argument("--class", dest="protected_class")
    licence_list.add_argument("--site")
    licence_list.add_argument("--on")
    licence_list.set_defaults(handler=_licence_list)

    licence_show = sub.add_parser("licence-show", help="show a licence")
    licence_show.add_argument("licence")
    licence_show.add_argument("--on")
    licence_show.set_defaults(handler=_licence_show)

    licence_revoke = sub.add_parser("licence-revoke", help="revoke a licence")
    licence_revoke.add_argument("licence")
    licence_revoke.add_argument("--reason", required=True)
    licence_revoke.add_argument("--on")
    licence_revoke.set_defaults(handler=_licence_revoke)

    mitigation_add = sub.add_parser("mitigation-add", help="plan a mitigation action")
    mitigation_add.add_argument("site")
    mitigation_add.add_argument(
        "--kind",
        required=True,
        help="nest_box, bat_box, pond_creation, hedge_planting," " fencing or signage",
    )
    mitigation_add.add_argument("--title", required=True)
    mitigation_add.add_argument("--planned-on", required=True)
    mitigation_add.add_argument("--estimated-cost", required=True, help="e.g. 450.00")
    mitigation_add.add_argument("--licence")
    mitigation_add.add_argument("--notes")
    mitigation_add.add_argument("--on")
    mitigation_add.set_defaults(handler=_mitigation_add)

    mitigation_list = sub.add_parser("mitigation-list", help="list mitigation")
    mitigation_list.add_argument("--site")
    mitigation_list.add_argument("--status")
    mitigation_list.add_argument("--kind")
    mitigation_list.add_argument("--on")
    mitigation_list.set_defaults(handler=_mitigation_list)

    mitigation_show = sub.add_parser("mitigation-show", help="show a mitigation")
    mitigation_show.add_argument("mitigation")
    mitigation_show.add_argument("--on")
    mitigation_show.set_defaults(handler=_mitigation_show)

    mitigation_status = sub.add_parser(
        "mitigation-status", help="complete or cancel a mitigation"
    )
    mitigation_status.add_argument("mitigation")
    mitigation_status.add_argument("status", help="completed or cancelled")
    mitigation_status.add_argument("--actual-cost", help="e.g. 512.40")
    mitigation_status.add_argument("--reason")
    mitigation_status.add_argument("--on", help="completion date")
    mitigation_status.set_defaults(handler=_mitigation_status)

    survey = sub.add_parser("survey", help="record a habitat condition survey")
    survey.add_argument("site")
    survey.add_argument("--score", type=int, required=True, help="0 to 100")
    survey.add_argument("--surveyed-on", required=True)
    survey.add_argument("--surveyor", help="person code")
    survey.add_argument("--method")
    survey.add_argument("--notes")
    survey.add_argument("--on")
    survey.set_defaults(handler=_survey)

    surveys = sub.add_parser("surveys", help="list a site's condition surveys")
    surveys.add_argument("site")
    surveys.set_defaults(handler=_surveys)

    invasive_add = sub.add_parser("invasive-add", help="record an invasive stand")
    invasive_add.add_argument("site")
    invasive_add.add_argument(
        "--species",
        required=True,
        help="japanese_knotweed, himalayan_balsam, rhododendron" " or giant_hogweed",
    )
    invasive_add.add_argument("--area-sqm", type=int, required=True)
    invasive_add.add_argument("--discovered-on", required=True)
    invasive_add.add_argument("--notes")
    invasive_add.add_argument("--on")
    invasive_add.set_defaults(handler=_invasive_add)

    invasive_list = sub.add_parser("invasive-list", help="list invasive stands")
    invasive_list.add_argument("--site")
    invasive_list.add_argument("--species")
    invasive_list.add_argument("--status")
    invasive_list.add_argument("--on")
    invasive_list.set_defaults(handler=_invasive_list)

    invasive_show = sub.add_parser("invasive-show", help="show an invasive stand")
    invasive_show.add_argument("stand")
    invasive_show.add_argument("--on")
    invasive_show.set_defaults(handler=_invasive_show)

    treatment = sub.add_parser("invasive-treatment", help="record a treatment round")
    treatment.add_argument("stand")
    treatment.add_argument(
        "--method",
        required=True,
        help="herbicide, cutting, digging, burning, grazing or covering",
    )
    treatment.add_argument("--treated-on", required=True)
    treatment.add_argument("--cost", required=True, help="e.g. 900.00")
    treatment.add_argument("--contractor")
    treatment.add_argument("--notes")
    treatment.add_argument("--on")
    treatment.set_defaults(handler=_invasive_treatment)

    check = sub.add_parser("invasive-check", help="record a regrowth check")
    check.add_argument("stand")
    check.add_argument("--checked-on", required=True)
    check.add_argument("--present", action="store_true", help="species still present")
    check.add_argument("--area-sqm", type=int, help="area present, if present")
    check.add_argument("--checker", help="person code")
    check.add_argument("--notes")
    check.add_argument("--on")
    check.set_defaults(handler=_invasive_check)

    invasive_status = sub.add_parser(
        "invasive-status", help="declare eradicated or reactivate a stand"
    )
    invasive_status.add_argument("stand")
    invasive_status.add_argument("status", help="eradicated or active")
    invasive_status.add_argument("--reason")
    invasive_status.add_argument("--on")
    invasive_status.set_defaults(handler=_invasive_status)

    works = sub.add_parser(
        "works-check", help="may works go ahead at a site on these dates"
    )
    works.add_argument("site")
    works.add_argument("--from", dest="from_on", required=True)
    works.add_argument("--to", dest="to_on", required=True)
    works.add_argument(
        "--kind",
        help="groundworks, clearance, construction, planting or inspection",
    )
    works.set_defaults(handler=_works_check)

    restrictions = sub.add_parser(
        "restrictions", help="seasonal restrictions in force on a date"
    )
    restrictions.add_argument("--on")
    restrictions.set_defaults(handler=_restrictions)

    due = sub.add_parser("due", help="reviews, licences, mitigation and stands owed")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="habitats, species, stands and spend")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
