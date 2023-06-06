"""CLI handlers for controlled documents."""

from __future__ import annotations

import argparse
from typing import Any

from . import documents
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _create(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.create_document(
        store,
        args.actor,
        title=args.title,
        kind=args.kind,
        owner_ref=args.owner,
        audience_roles=args.role,
        review_months=args.review_months,
    )


def _draft(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.draft_version(
        store,
        args.actor,
        args.document,
        summary=args.summary,
        author_ref=args.author,
    )


def _approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.approve_version(
        store,
        args.actor,
        args.document,
        approver_ref=args.approver,
        effective_on=parse_date(args.effective),
        on=optional_on(args),
    )


def _acknowledge(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.acknowledge(
        store,
        args.actor,
        args.document,
        person_ref=args.person,
        on=optional_on(args),
    )


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.withdraw_document(store, args.actor, args.document, note=args.note)


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.show(store, args.document, on=optional_on(args))


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = documents.list_documents(
        store, status=args.status, kind=args.kind, on=optional_on(args)
    )
    return {"documents": rows, "count": len(rows)}


def _outstanding(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.outstanding(store, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.review_due(
        store, on=optional_on(args), within_days=args.within_days
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return documents.compliance_report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("document", help="controlled documents")
    sub = cmd.add_subparsers(dest="document_command", required=True)

    create = sub.add_parser("create", help="create a controlled document")
    create.add_argument("title")
    create.add_argument("--kind", required=True)
    create.add_argument("--owner", required=True)
    create.add_argument("--role", action="append", required=True)
    create.add_argument("--review-months", type=int, default=12)
    create.set_defaults(handler=_create)

    draft = sub.add_parser("draft", help="draft a new version")
    draft.add_argument("document")
    draft.add_argument("--summary", required=True)
    draft.add_argument("--author", required=True)
    draft.set_defaults(handler=_draft)

    approve = sub.add_parser("approve", help="approve the draft version")
    approve.add_argument("document")
    approve.add_argument("--approver", required=True)
    approve.add_argument("--effective", required=True)
    approve.add_argument("--on")
    approve.set_defaults(handler=_approve)

    acknowledge = sub.add_parser("acknowledge", help="acknowledge the current version")
    acknowledge.add_argument("document")
    acknowledge.add_argument("--person", required=True)
    acknowledge.add_argument("--on")
    acknowledge.set_defaults(handler=_acknowledge)

    withdraw = sub.add_parser("withdraw", help="withdraw a document")
    withdraw.add_argument("document")
    withdraw.add_argument("--note", required=True)
    withdraw.set_defaults(handler=_withdraw)

    show = sub.add_parser("show", help="show one document")
    show.add_argument("document")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="list documents")
    listing.add_argument("--status")
    listing.add_argument("--kind")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    outstanding = sub.add_parser(
        "outstanding", help="who still owes an acknowledgement"
    )
    outstanding.add_argument("--on")
    outstanding.set_defaults(handler=_outstanding)

    due = sub.add_parser("due", help="reviews falling due")
    due.add_argument("--on")
    due.add_argument("--within-days", type=int, default=90)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="acknowledgement compliance")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
