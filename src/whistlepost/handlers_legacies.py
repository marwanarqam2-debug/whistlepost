"""CLI handlers for legacies: pledges, estates and restricted funds."""

from __future__ import annotations

import argparse
from typing import Any

from . import legacies
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _money(args: argparse.Namespace, name: str) -> int | None:
    value = getattr(args, name)
    return parse_money_cents(value) if value else None


def _pledge_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.add_pledge(
        store,
        args.actor,
        supporter_name=args.supporter_name,
        kind=args.kind,
        estimated_cents=_money(args, "estimate") or 0,
        share_percent=args.share,
        asset_description=args.asset or "",
        restriction_category=args.restriction or "unrestricted",
        restriction_text=args.restriction_text or "",
        member_ref=args.member,
        contact_email=args.email or "",
        contact_phone=args.phone or "",
        pledged_on=parse_date(args.pledged_on) if args.pledged_on else None,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _pledge_confirm(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.confirm_pledge(
        store,
        args.actor,
        args.pledge,
        confirmed_on=parse_date(args.confirmed_on) if args.confirmed_on else None,
        on=optional_on(args),
    )


def _pledge_withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.withdraw_pledge(
        store,
        args.actor,
        args.pledge,
        reason=args.reason,
        withdrawn_on=parse_date(args.withdrawn_on) if args.withdrawn_on else None,
        on=optional_on(args),
    )


def _pledge_revise(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.revise_pledge(
        store,
        args.actor,
        args.pledge,
        estimated_cents=_money(args, "estimate"),
        share_percent=args.share,
        reason=args.reason,
        on=optional_on(args),
    )


def _pledge_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_pledges(
        store,
        status=args.status,
        kind=args.kind,
        restriction_category=args.restriction,
        on=optional_on(args),
    )
    return {"pledges": rows, "count": len(rows)}


def _pledge_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.show_pledge(store, args.pledge, on=optional_on(args))


def _estate_open(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.open_estate(
        store,
        args.actor,
        deceased_name=args.deceased or "",
        pledge_ref=args.pledge,
        date_of_death=parse_date(args.died_on),
        notified_on=parse_date(args.notified_on) if args.notified_on else None,
        executor_name=args.executor,
        executor_firm=args.executor_firm or "",
        solicitor_name=args.solicitor or "",
        solicitor_firm=args.solicitor_firm or "",
        kind=args.kind,
        expected_cents=_money(args, "expected"),
        share_percent=args.share,
        asset_description=args.asset or "",
        restriction_category=args.restriction,
        restriction_text=args.restriction_text or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _estate_probate(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.apply_probate(
        store,
        args.actor,
        args.estate,
        applied_on=parse_date(args.applied_on) if args.applied_on else None,
        on=optional_on(args),
    )


def _estate_grant(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.grant_probate(
        store,
        args.actor,
        args.estate,
        granted_on=parse_date(args.granted_on) if args.granted_on else None,
        on=optional_on(args),
    )


def _estate_distribute(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.begin_distributing(
        store, args.actor, args.estate, on=optional_on(args)
    )


def _estate_contest(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.contest_estate(
        store,
        args.actor,
        args.estate,
        reason=args.reason,
        contested_on=parse_date(args.contested_on) if args.contested_on else None,
        on=optional_on(args),
    )


def _estate_resolve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.resolve_contest(
        store,
        args.actor,
        args.estate,
        resolution=args.resolution,
        on=optional_on(args),
    )


def _estate_expected(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.revise_expected(
        store,
        args.actor,
        args.estate,
        expected_cents=parse_money_cents(args.expected),
        reason=args.reason,
        on=optional_on(args),
    )


def _estate_final(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.set_final_entitlement(
        store,
        args.actor,
        args.estate,
        final_entitlement_cents=parse_money_cents(args.amount),
        reason=args.reason or "",
        on=optional_on(args),
    )


def _estate_acknowledge(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.acknowledge_executor(
        store,
        args.actor,
        args.estate,
        method=args.method or "letter",
        acknowledged_on=(
            parse_date(args.acknowledged_on) if args.acknowledged_on else None
        ),
        on=optional_on(args),
    )


def _estate_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.close_estate(
        store,
        args.actor,
        args.estate,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _estate_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_estates(
        store,
        status=args.status,
        restriction_category=args.restriction,
        kind=args.kind,
        on=optional_on(args),
    )
    return {"estates": rows, "count": len(rows)}


def _estate_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.show_estate(store, args.estate, on=optional_on(args))


def _receipt_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.record_receipt(
        store,
        args.actor,
        args.estate,
        amount_cents=parse_money_cents(args.amount),
        method=args.method or "transfer",
        interim=bool(args.interim),
        received_on=parse_date(args.received_on) if args.received_on else None,
        reference=args.reference or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _receipt_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_receipts(
        store, estate_ref=args.estate, interim_only=bool(args.interim_only)
    )
    return {"receipts": rows, "count": len(rows)}


def _cost_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.record_cost(
        store,
        args.actor,
        args.estate,
        kind=args.kind,
        amount_cents=parse_money_cents(args.amount),
        payee=args.payee or "",
        incurred_on=parse_date(args.incurred_on) if args.incurred_on else None,
        reference=args.reference or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _cost_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_costs(store, estate_ref=args.estate, kind=args.kind)
    return {"costs": rows, "count": len(rows)}


def _allocation_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.allocate(
        store,
        args.actor,
        args.estate,
        purpose_name=args.purpose,
        category=args.category,
        amount_cents=parse_money_cents(args.amount),
        appeal_ref=args.appeal,
        budget_ref=args.budget,
        cost_centre=args.cost_centre,
        allocated_on=parse_date(args.allocated_on) if args.allocated_on else None,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _allocation_release(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.release_allocation(
        store,
        args.actor,
        args.allocation,
        reason=args.reason,
        released_on=parse_date(args.released_on) if args.released_on else None,
        on=optional_on(args),
    )


def _allocation_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_allocations(
        store, estate_ref=args.estate, category=args.category, status=args.status
    )
    return {"allocations": rows, "count": len(rows)}


def _allocation_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.show_allocation(store, args.allocation)


def _spend_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.record_spend(
        store,
        args.actor,
        args.allocation,
        amount_cents=parse_money_cents(args.amount),
        description=args.description,
        payee=args.payee or "",
        spent_on=parse_date(args.spent_on) if args.spent_on else None,
        reference=args.reference or "",
        on=optional_on(args),
    )


def _spend_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_spends(store, allocation_ref=args.allocation)
    return {"spends": rows, "count": len(rows)}


def _recognition_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.record_recognition(
        store,
        args.actor,
        args.estate,
        kind=args.kind,
        inscription=args.inscription,
        location=args.location or "",
        recorded_on=parse_date(args.recorded_on) if args.recorded_on else None,
        on=optional_on(args),
    )


def _recognition_install(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.install_recognition(
        store,
        args.actor,
        args.recognition,
        installed_on=parse_date(args.installed_on) if args.installed_on else None,
        on=optional_on(args),
    )


def _recognition_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.cancel_recognition(
        store, args.actor, args.recognition, reason=args.reason, on=optional_on(args)
    )


def _recognition_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_recognitions(
        store, estate_ref=args.estate, status=args.status, kind=args.kind
    )
    return {"recognitions": rows, "count": len(rows)}


def _writeoff_propose(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.propose_writeoff(
        store,
        args.actor,
        args.estate,
        amount_cents=_money(args, "amount"),
        reason=args.reason,
        on=optional_on(args),
    )


def _writeoff_approve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.approve_writeoff(
        store,
        args.actor,
        args.writeoff,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _writeoff_reject(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.reject_writeoff(
        store,
        args.actor,
        args.writeoff,
        reason=args.reason,
        on=optional_on(args),
    )


def _writeoff_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = legacies.list_writeoffs(store, status=args.status, estate_ref=args.estate)
    return {"writeoffs": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.due_list(
        store,
        stale_probate_days=args.stale_days or legacies.STALE_PROBATE_DAYS,
        on=optional_on(args),
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return legacies.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "legacy", help="pledged legacies, estates in probate, restricted funds"
    )
    sub = cmd.add_subparsers(dest="legacy_command", required=True)

    pledge = sub.add_parser("pledge-add", help="record a supporter's pledged legacy")
    pledge.add_argument("supporter_name")
    pledge.add_argument(
        "--kind", required=True, help="pecuniary, residuary_share or specific_asset"
    )
    pledge.add_argument("--estimate", help="estimated value, e.g. 10000.00")
    pledge.add_argument("--share", type=int, help="residuary share percent, 1-100")
    pledge.add_argument("--asset", help="specific asset description")
    pledge.add_argument(
        "--restriction",
        help="unrestricted, locomotive, rolling_stock, track, stations,"
        " education or general",
    )
    pledge.add_argument("--restriction-text", help="the restriction in words")
    pledge.add_argument("--member", help="supporter member code")
    pledge.add_argument("--email")
    pledge.add_argument("--phone")
    pledge.add_argument("--pledged-on")
    pledge.add_argument("--notes")
    pledge.add_argument("--on")
    pledge.set_defaults(handler=_pledge_add)

    confirm = sub.add_parser("pledge-confirm", help="confirm a pledge in writing")
    confirm.add_argument("pledge")
    confirm.add_argument("--confirmed-on")
    confirm.add_argument("--on")
    confirm.set_defaults(handler=_pledge_confirm)

    withdraw = sub.add_parser("pledge-withdraw", help="withdraw a pledge")
    withdraw.add_argument("pledge")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--withdrawn-on")
    withdraw.add_argument("--on")
    withdraw.set_defaults(handler=_pledge_withdraw)

    revise = sub.add_parser("pledge-revise", help="revise a pledge estimate/share")
    revise.add_argument("pledge")
    revise.add_argument("--estimate", help="new estimated value, e.g. 12000.00")
    revise.add_argument("--share", type=int, help="new residuary share percent")
    revise.add_argument("--reason", required=True)
    revise.add_argument("--on")
    revise.set_defaults(handler=_pledge_revise)

    plist = sub.add_parser("pledge-list", help="list pledged legacies")
    plist.add_argument("--status")
    plist.add_argument("--kind")
    plist.add_argument("--restriction")
    plist.add_argument("--on")
    plist.set_defaults(handler=_pledge_list)

    pshow = sub.add_parser("pledge-show", help="show a pledge and its estate")
    pshow.add_argument("pledge")
    pshow.add_argument("--on")
    pshow.set_defaults(handler=_pledge_show)

    estate = sub.add_parser("estate-open", help="open an estate on notification")
    estate.add_argument("--deceased", help="deceased name (default: the supporter)")
    estate.add_argument("--pledge", help="pledge this estate matures")
    estate.add_argument("--died-on", required=True, help="date of death")
    estate.add_argument("--notified-on")
    estate.add_argument("--executor", required=True, help="executor name")
    estate.add_argument("--executor-firm")
    estate.add_argument("--solicitor")
    estate.add_argument("--solicitor-firm")
    estate.add_argument("--kind", help="pecuniary, residuary_share or specific_asset")
    estate.add_argument("--expected", help="expected value, e.g. 25000.00")
    estate.add_argument("--share", type=int, help="residuary share percent, 1-100")
    estate.add_argument("--asset", help="specific asset description")
    estate.add_argument("--restriction", help="restriction category")
    estate.add_argument("--restriction-text")
    estate.add_argument("--notes")
    estate.add_argument("--on")
    estate.set_defaults(handler=_estate_open)

    probate = sub.add_parser("estate-probate", help="probate application lodged")
    probate.add_argument("estate")
    probate.add_argument("--applied-on")
    probate.add_argument("--on")
    probate.set_defaults(handler=_estate_probate)

    grant = sub.add_parser("estate-grant", help="record the grant of probate")
    grant.add_argument("estate")
    grant.add_argument("--granted-on")
    grant.add_argument("--on")
    grant.set_defaults(handler=_estate_grant)

    distribute = sub.add_parser(
        "estate-distribute", help="begin distributing received money"
    )
    distribute.add_argument("estate")
    distribute.add_argument("--on")
    distribute.set_defaults(handler=_estate_distribute)

    contest = sub.add_parser("estate-contest", help="mark an estate contested")
    contest.add_argument("estate")
    contest.add_argument("--reason", required=True)
    contest.add_argument("--contested-on")
    contest.add_argument("--on")
    contest.set_defaults(handler=_estate_contest)

    resolve = sub.add_parser("estate-resolve", help="resolve a contested estate")
    resolve.add_argument("estate")
    resolve.add_argument("--resolution", required=True)
    resolve.add_argument("--on")
    resolve.set_defaults(handler=_estate_resolve)

    expected = sub.add_parser("estate-expected", help="revise the expected value")
    expected.add_argument("estate")
    expected.add_argument("--expected", required=True, help="e.g. 30000.00")
    expected.add_argument("--reason", required=True)
    expected.add_argument("--on")
    expected.set_defaults(handler=_estate_expected)

    final = sub.add_parser("estate-final", help="state the final entitlement")
    final.add_argument("estate")
    final.add_argument("--amount", required=True, help="e.g. 28500.00")
    final.add_argument("--reason", help="required when restating")
    final.add_argument("--on")
    final.set_defaults(handler=_estate_final)

    ack = sub.add_parser("estate-acknowledge", help="acknowledge the executors")
    ack.add_argument("estate")
    ack.add_argument("--method", help="letter, email, phone or visit")
    ack.add_argument("--acknowledged-on")
    ack.add_argument("--on")
    ack.set_defaults(handler=_estate_acknowledge)

    close = sub.add_parser("estate-close", help="close a reconciled estate")
    close.add_argument("estate")
    close.add_argument("--reason")
    close.add_argument("--on")
    close.set_defaults(handler=_estate_close)

    elist = sub.add_parser("estate-list", help="list estates")
    elist.add_argument("--status")
    elist.add_argument("--restriction")
    elist.add_argument("--kind")
    elist.add_argument("--on")
    elist.set_defaults(handler=_estate_list)

    eshow = sub.add_parser("estate-show", help="show an estate and its ledgers")
    eshow.add_argument("estate")
    eshow.add_argument("--on")
    eshow.set_defaults(handler=_estate_show)

    receipt = sub.add_parser("receipt-add", help="record money received")
    receipt.add_argument("estate")
    receipt.add_argument("--amount", required=True, help="e.g. 5000.00")
    receipt.add_argument("--method", help="transfer, cheque, cash or asset_sale")
    receipt.add_argument(
        "--interim",
        action="store_true",
        help="interim receipt before the grant (capped at half expected)",
    )
    receipt.add_argument("--received-on")
    receipt.add_argument("--reference")
    receipt.add_argument("--notes")
    receipt.add_argument("--on")
    receipt.set_defaults(handler=_receipt_add)

    rlist = sub.add_parser("receipt-list", help="list receipts")
    rlist.add_argument("--estate")
    rlist.add_argument("--interim-only", action="store_true")
    rlist.set_defaults(handler=_receipt_list)

    cost = sub.add_parser("cost-add", help="record a cost against an estate")
    cost.add_argument("estate")
    cost.add_argument(
        "--kind",
        required=True,
        help="legal, administration, valuation, tax or other",
    )
    cost.add_argument("--amount", required=True, help="e.g. 750.00")
    cost.add_argument("--payee")
    cost.add_argument("--incurred-on")
    cost.add_argument("--reference")
    cost.add_argument("--notes")
    cost.add_argument("--on")
    cost.set_defaults(handler=_cost_add)

    clist = sub.add_parser("cost-list", help="list estate costs")
    clist.add_argument("--estate")
    clist.add_argument("--kind")
    clist.set_defaults(handler=_cost_list)

    allocation = sub.add_parser(
        "allocation-add", help="allocate net received money to a purpose"
    )
    allocation.add_argument("estate")
    allocation.add_argument("--purpose", required=True)
    allocation.add_argument(
        "--category",
        required=True,
        help="locomotive, rolling_stock, track, stations, education or general",
    )
    allocation.add_argument("--amount", required=True, help="e.g. 8000.00")
    allocation.add_argument("--appeal", help="appeal code this funds")
    allocation.add_argument("--budget", help="approved budget code")
    allocation.add_argument("--cost-centre", help="budget cost centre")
    allocation.add_argument("--allocated-on")
    allocation.add_argument("--notes")
    allocation.add_argument("--on")
    allocation.set_defaults(handler=_allocation_add)

    release = sub.add_parser("allocation-release", help="release an unspent allocation")
    release.add_argument("allocation")
    release.add_argument("--reason", required=True)
    release.add_argument("--released-on")
    release.add_argument("--on")
    release.set_defaults(handler=_allocation_release)

    alist = sub.add_parser("allocation-list", help="list allocations")
    alist.add_argument("--estate")
    alist.add_argument("--category")
    alist.add_argument("--status")
    alist.set_defaults(handler=_allocation_list)

    ashow = sub.add_parser("allocation-show", help="show an allocation and spends")
    ashow.add_argument("allocation")
    ashow.set_defaults(handler=_allocation_show)

    spend = sub.add_parser("spend-add", help="spend against an allocation")
    spend.add_argument("allocation")
    spend.add_argument("--amount", required=True, help="e.g. 1200.00")
    spend.add_argument("--description", required=True)
    spend.add_argument("--payee")
    spend.add_argument("--spent-on")
    spend.add_argument("--reference")
    spend.add_argument("--on")
    spend.set_defaults(handler=_spend_add)

    slist = sub.add_parser("spend-list", help="list allocation spends")
    slist.add_argument("--allocation")
    slist.set_defaults(handler=_spend_list)

    recognition = sub.add_parser(
        "recognition-add", help="plan memorial recognition (received-money gate)"
    )
    recognition.add_argument("estate")
    recognition.add_argument("--kind", required=True, help="plaque or naming")
    recognition.add_argument("--inscription", required=True)
    recognition.add_argument("--location")
    recognition.add_argument("--recorded-on")
    recognition.add_argument("--on")
    recognition.set_defaults(handler=_recognition_add)

    install = sub.add_parser("recognition-install", help="install recognition")
    install.add_argument("recognition")
    install.add_argument("--installed-on")
    install.add_argument("--on")
    install.set_defaults(handler=_recognition_install)

    rcancel = sub.add_parser("recognition-cancel", help="cancel planned recognition")
    rcancel.add_argument("recognition")
    rcancel.add_argument("--reason", required=True)
    rcancel.add_argument("--on")
    rcancel.set_defaults(handler=_recognition_cancel)

    reclist = sub.add_parser("recognition-list", help="list recognitions")
    reclist.add_argument("--estate")
    reclist.add_argument("--status")
    reclist.add_argument("--kind")
    reclist.set_defaults(handler=_recognition_list)

    propose = sub.add_parser(
        "writeoff-propose", help="propose writing off an estate shortfall"
    )
    propose.add_argument("estate")
    propose.add_argument("--amount", help="default: the whole shortfall")
    propose.add_argument("--reason", required=True)
    propose.add_argument("--on")
    propose.set_defaults(handler=_writeoff_propose)

    approve = sub.add_parser("writeoff-approve", help="approve a write-off (closes)")
    approve.add_argument("writeoff")
    approve.add_argument("--reason")
    approve.add_argument("--on")
    approve.set_defaults(handler=_writeoff_approve)

    reject = sub.add_parser("writeoff-reject", help="reject a write-off")
    reject.add_argument("writeoff")
    reject.add_argument("--reason", required=True)
    reject.add_argument("--on")
    reject.set_defaults(handler=_writeoff_reject)

    wlist = sub.add_parser("writeoff-list", help="list write-offs")
    wlist.add_argument("--status")
    wlist.add_argument("--estate")
    wlist.set_defaults(handler=_writeoff_list)

    due = sub.add_parser("due", help="stale probate, contests, unallocated money")
    due.add_argument("--stale-days", type=int, help="probate staleness threshold")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="legacy pipeline report")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
