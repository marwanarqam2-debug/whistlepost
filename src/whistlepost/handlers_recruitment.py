"""CLI handlers for volunteer recruitment."""

from __future__ import annotations

import argparse
from typing import Any

from . import recruitment
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _campaign_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recruitment.create_campaign(
        store,
        args.actor,
        title=args.title,
        target_role=args.role,
        target_count=args.target,
        opens_on=parse_date(args.opens),
        closes_on=parse_date(args.closes),
        notes=args.notes or "",
    )


def _campaign_status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return recruitment.set_campaign_status(
            store,
            args.actor,
            args.campaign,
            status,
            on=optional_on(args),
            force=getattr(args, "force", False),
        )

    return handler


def _campaign_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = recruitment.list_campaigns(store, status=args.status)
    return {"campaigns": rows, "count": len(rows)}


def _campaign_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recruitment.show_campaign(store, args.campaign)


def _applicant_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recruitment.add_applicant(
        store,
        args.actor,
        campaign_ref=args.campaign,
        name=args.name,
        contact=args.contact,
        source=args.source,
        applied_on=parse_date(args.applied) if args.applied else None,
    )


def _applicant_advance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recruitment.advance_applicant(
        store,
        args.actor,
        args.applicant,
        args.stage,
        on=optional_on(args),
        reason=args.reason or "",
        note=args.note or "",
        person_code_new=args.person_code,
        person_ref=args.person,
    )


def _applicant_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = recruitment.list_applicants(
        store, campaign_ref=args.campaign, stage=args.stage, on=optional_on(args)
    )
    return {"applicants": rows, "count": len(rows)}


def _applicant_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recruitment.show_applicant(store, args.applicant, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return recruitment.recruitment_report(
        store,
        campaign_ref=args.campaign,
        on=optional_on(args),
        stale_days=args.stale_days,
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "recruit", help="volunteer recruitment campaigns and applicants"
    )
    sub = cmd.add_subparsers(dest="recruit_command", required=True)

    campaign = sub.add_parser("campaign", help="recruitment campaigns")
    campaign_sub = campaign.add_subparsers(dest="campaign_command", required=True)
    add = campaign_sub.add_parser("add", help="create a draft campaign")
    add.add_argument("title")
    add.add_argument("--role", choices=recruitment.TARGET_ROLES, required=True)
    add.add_argument("--target", type=int, required=True)
    add.add_argument("--opens", required=True)
    add.add_argument("--closes", required=True)
    add.add_argument("--notes")
    add.set_defaults(handler=_campaign_add)
    for name, help_text in (
        ("open", "open a draft campaign to applicants"),
        ("close", "close a campaign (force withdraws the undecided)"),
        ("cancel", "cancel a campaign (force withdraws the undecided)"),
    ):
        action = campaign_sub.add_parser(name, help=help_text)
        action.add_argument("campaign")
        action.add_argument("--on")
        if name in ("close", "cancel"):
            action.add_argument("--force", action="store_true")
        status = {"open": "open", "close": "closed", "cancel": "cancelled"}[name]
        action.set_defaults(handler=_campaign_status(status))
    listing = campaign_sub.add_parser("list", help="campaigns on the book")
    listing.add_argument("--status", choices=tuple(recruitment.CAMPAIGN_STATUSES))
    listing.set_defaults(handler=_campaign_list)
    show = campaign_sub.add_parser("show", help="one campaign and its funnel")
    show.add_argument("campaign")
    show.set_defaults(handler=_campaign_show)

    applicant = sub.add_parser("applicant", help="campaign applicants")
    applicant_sub = applicant.add_subparsers(dest="applicant_command", required=True)
    add_a = applicant_sub.add_parser("add", help="record an application")
    add_a.add_argument("campaign")
    add_a.add_argument("name")
    add_a.add_argument("--contact", required=True)
    add_a.add_argument("--source", choices=recruitment.SOURCES, required=True)
    add_a.add_argument("--applied")
    add_a.set_defaults(handler=_applicant_add)
    advance = applicant_sub.add_parser(
        "advance", help="move an applicant to the next stage or decide them"
    )
    advance.add_argument("applicant")
    advance.add_argument("stage", choices=tuple(recruitment.STAGES))
    advance.add_argument("--on")
    advance.add_argument("--reason", help="required for rejected/withdrawn")
    advance.add_argument("--note")
    advance.add_argument("--person-code", help="new crew-book code when accepting")
    advance.add_argument("--person", help="existing person to link when accepting")
    advance.set_defaults(handler=_applicant_advance)
    list_a = applicant_sub.add_parser("list", help="applicants in the funnel")
    list_a.add_argument("--campaign")
    list_a.add_argument("--stage", choices=tuple(recruitment.STAGES))
    list_a.add_argument("--on")
    list_a.set_defaults(handler=_applicant_list)
    show_a = applicant_sub.add_parser("show", help="one applicant and history")
    show_a.add_argument("applicant")
    show_a.add_argument("--on")
    show_a.set_defaults(handler=_applicant_show)

    report = sub.add_parser(
        "report", help="funnel conversion, source yield and stale applicants"
    )
    report.add_argument("--campaign")
    report.add_argument("--on")
    report.add_argument(
        "--stale-days", type=int, default=recruitment.DEFAULT_STALE_DAYS
    )
    report.set_defaults(handler=_report)
