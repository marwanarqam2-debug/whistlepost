"""CLI handlers for asset sponsorship and naming."""

from __future__ import annotations

import argparse
from typing import Any

from . import sponsorships
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _rates(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.rate_card()


def _asset_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.register_asset(
        store,
        args.actor,
        code=args.code,
        kind=args.kind,
        tier=args.tier,
        ref=args.ref,
        name=args.name or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _asset_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.set_asset_status(
        store,
        args.actor,
        args.asset,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _asset_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = sponsorships.list_assets(
        store,
        status=args.status,
        kind=args.kind,
        tier=args.tier,
        availability=args.availability,
        on=optional_on(args),
    )
    return {"assets": rows, "count": len(rows)}


def _asset_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.show_asset(store, args.asset, on=optional_on(args))


def _sponsor_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.add_sponsor(
        store,
        args.actor,
        name=args.name,
        kind=args.kind or "company",
        contact_name=args.contact_name or "",
        contact_email=args.contact_email or "",
        contact_phone=args.contact_phone or "",
        customer_ref=args.customer,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _sponsor_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.set_sponsor_status(
        store,
        args.actor,
        args.sponsor,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _sponsor_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = sponsorships.list_sponsors(
        store, status=args.status, kind=args.kind, on=optional_on(args)
    )
    return {"sponsors": rows, "count": len(rows)}


def _sponsor_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.show_sponsor(store, args.sponsor, on=optional_on(args))


def _agreement_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.create_agreement(
        store,
        args.actor,
        sponsor_ref=args.sponsor,
        asset_ref=args.asset,
        starts_on=parse_date(args.starts_on),
        years=args.years,
        billing_cycle=args.billing or "annual",
        naming_rights=bool(args.naming),
        display_name=args.display_name or "",
        on=optional_on(args),
    )


def _agreement_activate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.activate_agreement(
        store, args.actor, args.agreement, on=optional_on(args)
    )


def _agreement_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.cancel_agreement(
        store,
        args.actor,
        args.agreement,
        reason=args.reason,
        on=optional_on(args),
    )


def _agreement_terminate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.terminate_agreement(
        store,
        args.actor,
        args.agreement,
        kind=args.kind,
        reason=args.reason,
        on=optional_on(args),
    )


def _agreement_renew(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.renew_agreement(
        store,
        args.actor,
        args.agreement,
        years=args.years,
        billing_cycle=args.billing,
        on=optional_on(args),
    )


def _agreement_expire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.expire_agreements(store, args.actor, on=optional_on(args))


def _agreement_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = sponsorships.list_agreements(
        store,
        status=args.status,
        sponsor_ref=args.sponsor,
        asset_ref=args.asset,
        overdue_only=bool(args.overdue_only),
        on=optional_on(args),
    )
    return {"agreements": rows, "count": len(rows)}


def _agreement_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.show_agreement(store, args.agreement, on=optional_on(args))


def _instalment_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = sponsorships.list_instalments(
        store,
        agreement_ref=args.agreement,
        status=args.status,
        on=optional_on(args),
    )
    return {"instalments": rows, "count": len(rows)}


def _payment_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.record_payment(
        store,
        args.actor,
        args.instalment,
        amount_cents=parse_money_cents(args.amount),
        method=args.method or "bank_transfer",
        reference=args.reference or "",
        paid_on=parse_date(args.paid_on) if args.paid_on else None,
        on=optional_on(args),
    )


def _plaque_propose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.propose_plaque(
        store, args.actor, args.agreement, text=args.text, on=optional_on(args)
    )


def _plaque_approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.approve_plaque(
        store,
        args.actor,
        args.plaque,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _plaque_reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.reject_plaque(
        store,
        args.actor,
        args.plaque,
        reason=args.reason,
        on=optional_on(args),
    )


def _plaque_install(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.install_plaque(
        store, args.actor, args.plaque, on=optional_on(args)
    )


def _plaque_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = sponsorships.list_plaques(
        store, agreement_ref=args.agreement, status=args.status
    )
    return {"plaques": rows, "count": len(rows)}


def _benefit_use(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.record_benefit_use(
        store,
        args.actor,
        args.agreement,
        kind=args.kind,
        quantity=args.quantity or 1,
        used_on=parse_date(args.used_on) if args.used_on else None,
        guest_name=args.guest or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _benefit_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = sponsorships.list_benefit_uses(
        store, agreement_ref=args.agreement, kind=args.kind
    )
    return {"benefit_uses": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.due_list(
        store,
        on=optional_on(args),
        within_days=args.within_days if args.within_days is not None else 90,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return sponsorships.report(
        store,
        on=optional_on(args),
        expiring_days=(args.expiring_days if args.expiring_days is not None else 90),
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "sponsorship", help="asset sponsorship, naming and benefits"
    )
    sub = cmd.add_subparsers(dest="sponsorship_command", required=True)

    rates = sub.add_parser("rates", help="show the sponsorship rate card")
    rates.set_defaults(handler=_rates)

    asset = sub.add_parser("asset-add", help="register a sponsorable asset")
    asset.add_argument("code")
    asset.add_argument(
        "--kind",
        required=True,
        help="locomotive, vehicle, station, structure, signal_box, other",
    )
    asset.add_argument("--tier", required=True, help="exclusive or shared")
    asset.add_argument("--ref", help="real row this asset stands for")
    asset.add_argument("--name", help="name snapshot (default from --ref)")
    asset.add_argument("--notes")
    asset.add_argument("--on")
    asset.set_defaults(handler=_asset_add)

    astatus = sub.add_parser("asset-status", help="retire or revive an asset")
    astatus.add_argument("asset")
    astatus.add_argument("status", help="active or retired")
    astatus.add_argument("--reason")
    astatus.add_argument("--on")
    astatus.set_defaults(handler=_asset_status)

    alist = sub.add_parser("asset-list", help="list sponsorable assets")
    alist.add_argument("--status")
    alist.add_argument("--kind")
    alist.add_argument("--tier")
    alist.add_argument("--availability")
    alist.add_argument("--on")
    alist.set_defaults(handler=_asset_list)

    ashow = sub.add_parser("asset-show", help="show an asset and agreements")
    ashow.add_argument("asset")
    ashow.add_argument("--on")
    ashow.set_defaults(handler=_asset_show)

    sponsor = sub.add_parser("sponsor-add", help="add a sponsor")
    sponsor.add_argument("name")
    sponsor.add_argument("--kind", help="company, individual or trust")
    sponsor.add_argument("--contact-name")
    sponsor.add_argument("--contact-email")
    sponsor.add_argument("--contact-phone")
    sponsor.add_argument("--customer", help="billing customer code")
    sponsor.add_argument("--notes")
    sponsor.add_argument("--on")
    sponsor.set_defaults(handler=_sponsor_add)

    sstatus = sub.add_parser("sponsor-status", help="deactivate a sponsor")
    sstatus.add_argument("sponsor")
    sstatus.add_argument("status", help="active or inactive")
    sstatus.add_argument("--reason")
    sstatus.add_argument("--on")
    sstatus.set_defaults(handler=_sponsor_status)

    slist = sub.add_parser("sponsor-list", help="list sponsors")
    slist.add_argument("--status")
    slist.add_argument("--kind")
    slist.add_argument("--on")
    slist.set_defaults(handler=_sponsor_list)

    sshow = sub.add_parser("sponsor-show", help="show a sponsor")
    sshow.add_argument("sponsor")
    sshow.add_argument("--on")
    sshow.set_defaults(handler=_sponsor_show)

    agreement = sub.add_parser("agreement-add", help="draft an agreement")
    agreement.add_argument("--sponsor", required=True)
    agreement.add_argument("--asset", required=True)
    agreement.add_argument("--starts-on", required=True)
    agreement.add_argument("--years", type=int, required=True)
    agreement.add_argument("--billing", help="annual or quarterly")
    agreement.add_argument("--naming", action="store_true")
    agreement.add_argument("--display-name")
    agreement.add_argument("--on")
    agreement.set_defaults(handler=_agreement_add)

    activate = sub.add_parser(
        "agreement-activate", help="activate (first instalment paid)"
    )
    activate.add_argument("agreement")
    activate.add_argument("--on")
    activate.set_defaults(handler=_agreement_activate)

    cancel = sub.add_parser("agreement-cancel", help="cancel a draft")
    cancel.add_argument("agreement")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_agreement_cancel)

    terminate = sub.add_parser(
        "agreement-terminate", help="terminate an active agreement"
    )
    terminate.add_argument("agreement")
    terminate.add_argument(
        "--kind",
        required=True,
        help="non_payment, sponsor_request, mutual or breach",
    )
    terminate.add_argument("--reason", required=True)
    terminate.add_argument("--on")
    terminate.set_defaults(handler=_agreement_terminate)

    renew = sub.add_parser("agreement-renew", help="draft a renewal")
    renew.add_argument("agreement")
    renew.add_argument("--years", type=int)
    renew.add_argument("--billing", help="annual or quarterly")
    renew.add_argument("--on")
    renew.set_defaults(handler=_agreement_renew)

    expire = sub.add_parser(
        "agreement-expire", help="materialise expiry of ended terms"
    )
    expire.add_argument("--on")
    expire.set_defaults(handler=_agreement_expire)

    glist = sub.add_parser("agreement-list", help="list agreements")
    glist.add_argument("--status")
    glist.add_argument("--sponsor")
    glist.add_argument("--asset")
    glist.add_argument("--overdue-only", action="store_true")
    glist.add_argument("--on")
    glist.set_defaults(handler=_agreement_list)

    gshow = sub.add_parser(
        "agreement-show", help="show agreement, schedule and benefits"
    )
    gshow.add_argument("agreement")
    gshow.add_argument("--on")
    gshow.set_defaults(handler=_agreement_show)

    ilist = sub.add_parser("instalment-list", help="list instalments")
    ilist.add_argument("--agreement")
    ilist.add_argument("--status")
    ilist.add_argument("--on")
    ilist.set_defaults(handler=_instalment_list)

    payment = sub.add_parser("payment-add", help="pay an instalment")
    payment.add_argument("instalment")
    payment.add_argument("--amount", required=True, help="e.g. 5000.00")
    payment.add_argument("--method", help="bank_transfer, card, cash, cheque or other")
    payment.add_argument("--reference")
    payment.add_argument("--paid-on")
    payment.add_argument("--on")
    payment.set_defaults(handler=_payment_add)

    propose = sub.add_parser("plaque-propose", help="propose plaque text")
    propose.add_argument("agreement")
    propose.add_argument("--text", required=True)
    propose.add_argument("--on")
    propose.set_defaults(handler=_plaque_propose)

    approve = sub.add_parser("plaque-approve", help="approve plaque text")
    approve.add_argument("plaque")
    approve.add_argument("--reason")
    approve.add_argument("--on")
    approve.set_defaults(handler=_plaque_approve)

    reject = sub.add_parser("plaque-reject", help="reject plaque text")
    reject.add_argument("plaque")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    reject.set_defaults(handler=_plaque_reject)

    install = sub.add_parser("plaque-install", help="install a plaque")
    install.add_argument("plaque")
    install.add_argument("--on")
    install.set_defaults(handler=_plaque_install)

    plist = sub.add_parser("plaque-list", help="list plaques")
    plist.add_argument("--agreement")
    plist.add_argument("--status")
    plist.set_defaults(handler=_plaque_list)

    benefit = sub.add_parser("benefit-use", help="use a sponsor benefit")
    benefit.add_argument("agreement")
    benefit.add_argument(
        "--kind",
        required=True,
        help="footplate_ride, gala_ticket, cab_visit or workshop_tour",
    )
    benefit.add_argument("--quantity", type=int)
    benefit.add_argument("--used-on")
    benefit.add_argument("--guest")
    benefit.add_argument("--notes")
    benefit.add_argument("--on")
    benefit.set_defaults(handler=_benefit_use)

    blist = sub.add_parser("benefit-list", help="list benefit usage")
    blist.add_argument("--agreement")
    blist.add_argument("--kind")
    blist.set_defaults(handler=_benefit_list)

    due = sub.add_parser("due", help="overdue, expiring, plaques and lapsing benefits")
    due.add_argument("--within-days", type=int)
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="sponsorship income and coverage")
    report.add_argument("--expiring-days", type=int)
    report.add_argument("--on")
    report.set_defaults(handler=_report)
