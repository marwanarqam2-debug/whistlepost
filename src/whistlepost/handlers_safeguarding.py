"""CLI handlers for safeguarding."""

from __future__ import annotations

import argparse
from typing import Any

from . import safeguarding
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date


def _check_record(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.record_check(
        store,
        args.actor,
        args.person,
        kind=args.kind,
        certificate_no=args.certificate_no,
        issued_on=parse_date(args.issued_on),
        barred_lists=args.barred_lists,
        expires_on=parse_date(args.expires_on) if args.expires_on else None,
        update_service=args.update_service,
        notes=args.notes or "",
    )


def _check_revoke(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.revoke_check(store, args.actor, args.check, reason=args.reason)


def _checks(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = safeguarding.list_checks(store, person_ref=args.person, status=args.status)
    return {"checks": rows, "count": len(rows)}


def _training(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.record_training(
        store,
        args.actor,
        args.person,
        level=args.level,
        completed_on=parse_date(args.completed_on),
        provider=args.provider or "",
        expires_on=parse_date(args.expires_on) if args.expires_on else None,
    )


def _clearance(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.check_clearance(
        store, args.person, args.role, on=optional_on(args)
    )


def _assign(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.assign_role(
        store,
        args.actor,
        args.person,
        role=args.role,
        starts_on=parse_date(args.starts_on),
        ends_on=parse_date(args.ends_on) if args.ends_on else None,
        notes=args.notes or "",
    )


def _assignment_end(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.end_assignment(
        store, args.actor, args.assignment, reason=args.reason, on=optional_on(args)
    )


def _assignments(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = safeguarding.list_assignments(
        store, role=args.role, person_ref=args.person, status=args.status
    )
    return {"assignments": rows, "count": len(rows)}


def _concern_raise(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.raise_concern(
        store,
        args.actor,
        reporter=args.reporter,
        category=args.category,
        severity=args.severity,
        summary=args.summary,
        subject_ref=args.subject,
        on=optional_on(args),
    )


def _concern_refer(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.refer_concern(
        store,
        args.actor,
        args.concern,
        referred_to=args.referred_to,
        on=optional_on(args),
    )


def _concern_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.close_concern(
        store, args.actor, args.concern, outcome=args.outcome, on=optional_on(args)
    )


def _concerns(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = safeguarding.list_concerns(store, status=args.status, severity=args.severity)
    return {"concerns": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.safeguarding_due(
        store, on=optional_on(args), within_days=args.within_days
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return safeguarding.safeguarding_report(
        store,
        from_date=parse_date(args.from_date),
        to_date=parse_date(args.to_date),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "safeguarding", help="disclosure checks, cleared roles and concerns"
    )
    sub = cmd.add_subparsers(dest="safeguarding_command", required=True)
    roles = sorted(safeguarding.ROLE_REQUIREMENTS)

    check = sub.add_parser("check-record", help="record a disclosure check")
    check.add_argument("person")
    check.add_argument("--kind", choices=safeguarding.CHECK_KINDS, required=True)
    check.add_argument("--certificate-no", required=True)
    check.add_argument("--issued-on", required=True)
    check.add_argument(
        "--barred-lists", choices=safeguarding.BARRED_LISTS, default="none"
    )
    check.add_argument("--expires-on")
    check.add_argument("--update-service", action="store_true")
    check.add_argument("--notes")
    check.set_defaults(handler=_check_record)

    revoke = sub.add_parser("check-revoke", help="revoke the live check")
    revoke.add_argument("check")
    revoke.add_argument("--reason", required=True)
    revoke.set_defaults(handler=_check_revoke)

    checks = sub.add_parser("checks", help="the disclosure check register")
    checks.add_argument("--person")
    checks.add_argument("--status", choices=safeguarding.CHECK_STATUSES)
    checks.set_defaults(handler=_checks)

    training = sub.add_parser("training", help="record safeguarding training")
    training.add_argument("person")
    training.add_argument("--level", type=int, required=True)
    training.add_argument("--completed-on", required=True)
    training.add_argument("--provider")
    training.add_argument("--expires-on")
    training.set_defaults(handler=_training)

    clearance = sub.add_parser("clearance", help="is a person cleared for a role")
    clearance.add_argument("person")
    clearance.add_argument("--role", choices=roles, required=True)
    clearance.add_argument("--on")
    clearance.set_defaults(handler=_clearance)

    assign = sub.add_parser("assign", help="assign a cleared person to a role")
    assign.add_argument("person")
    assign.add_argument("--role", choices=roles, required=True)
    assign.add_argument("--starts-on", required=True)
    assign.add_argument("--ends-on")
    assign.add_argument("--notes")
    assign.set_defaults(handler=_assign)

    end = sub.add_parser("assignment-end", help="end a role assignment")
    end.add_argument("assignment")
    end.add_argument("--reason", required=True)
    end.add_argument("--on")
    end.set_defaults(handler=_assignment_end)

    assignments = sub.add_parser("assignments", help="safeguarded role assignments")
    assignments.add_argument("--role", choices=roles)
    assignments.add_argument("--person")
    assignments.add_argument(
        "--status", choices=tuple(safeguarding.ASSIGNMENT_STATUSES)
    )
    assignments.set_defaults(handler=_assignments)

    concern = sub.add_parser("concern-raise", help="raise a safeguarding concern")
    concern.add_argument("--reporter", required=True)
    concern.add_argument(
        "--category", choices=safeguarding.CONCERN_CATEGORIES, required=True
    )
    concern.add_argument(
        "--severity", choices=safeguarding.CONCERN_SEVERITIES, required=True
    )
    concern.add_argument("--summary", required=True)
    concern.add_argument("--subject")
    concern.add_argument("--on")
    concern.set_defaults(handler=_concern_raise)

    refer = sub.add_parser("concern-refer", help="refer a concern externally")
    refer.add_argument("concern")
    refer.add_argument(
        "--referred-to", choices=safeguarding.REFERRAL_BODIES, required=True
    )
    refer.add_argument("--on")
    refer.set_defaults(handler=_concern_refer)

    close = sub.add_parser("concern-close", help="close a concern with its outcome")
    close.add_argument("concern")
    close.add_argument("--outcome", required=True)
    close.add_argument("--on")
    close.set_defaults(handler=_concern_close)

    concerns = sub.add_parser("concerns", help="the concern log")
    concerns.add_argument("--status", choices=tuple(safeguarding.CONCERN_STATUSES))
    concerns.add_argument("--severity", choices=safeguarding.CONCERN_SEVERITIES)
    concerns.set_defaults(handler=_concerns)

    due = sub.add_parser("due", help="expiring checks and uncovered assignments")
    due.add_argument("--on")
    due.add_argument("--within-days", type=int, default=90)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="checks, assignments and concerns")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
