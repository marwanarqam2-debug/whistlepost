"""CLI handlers for railwayana auctions."""

from __future__ import annotations

import argparse
from typing import Any

from . import auctions
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _increments(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.increment_table()


def _sale_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.create_sale(
        store,
        args.actor,
        title=args.title,
        venue=args.venue,
        sale_on=parse_date(args.sale_on),
        buyer_premium_percent=(
            args.buyer_premium
            if args.buyer_premium is not None
            else auctions.DEFAULT_BUYER_PREMIUM_PERCENT
        ),
        seller_commission_percent=(
            args.seller_commission
            if args.seller_commission is not None
            else auctions.DEFAULT_SELLER_COMMISSION_PERCENT
        ),
        lot_fee_cents=parse_money_cents(args.lot_fee) if args.lot_fee else 0,
        payment_due_days=(
            args.payment_due_days
            if args.payment_due_days is not None
            else auctions.DEFAULT_PAYMENT_DUE_DAYS
        ),
        collection_due_days=(
            args.collection_due_days
            if args.collection_due_days is not None
            else auctions.DEFAULT_COLLECTION_DUE_DAYS
        ),
        return_due_days=(
            args.return_due_days
            if args.return_due_days is not None
            else auctions.DEFAULT_RETURN_DUE_DAYS
        ),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _sale_terms(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.update_sale_terms(
        store,
        args.actor,
        args.sale,
        title=args.title,
        venue=args.venue,
        sale_on=parse_date(args.sale_on) if args.sale_on else None,
        buyer_premium_percent=args.buyer_premium,
        seller_commission_percent=args.seller_commission,
        lot_fee_cents=(parse_money_cents(args.lot_fee) if args.lot_fee else None),
        payment_due_days=args.payment_due_days,
        collection_due_days=args.collection_due_days,
        return_due_days=args.return_due_days,
        on=optional_on(args),
    )


def _sale_catalogue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.catalogue_sale(store, args.actor, args.sale, on=optional_on(args))


def _sale_open(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.open_sale(store, args.actor, args.sale, on=optional_on(args))


def _sale_close(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.close_sale(store, args.actor, args.sale, on=optional_on(args))


def _sale_settle(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.settle_sale(store, args.actor, args.sale, on=optional_on(args))


def _sale_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.cancel_sale(
        store, args.actor, args.sale, reason=args.reason, on=optional_on(args)
    )


def _sale_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = auctions.list_sales(store, status=args.status, on=optional_on(args))
    return {"sales": rows, "count": len(rows)}


def _sale_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.show_sale(store, args.sale, on=optional_on(args))


def _lot_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.consign_lot(
        store,
        args.actor,
        args.sale,
        title=args.title,
        seller_name=args.seller,
        category=args.category,
        estimate_low_cents=parse_money_cents(args.estimate_low),
        estimate_high_cents=parse_money_cents(args.estimate_high),
        reserve_cents=parse_money_cents(args.reserve) if args.reserve else 0,
        lot_number=args.lot_number,
        seller_customer_ref=args.seller_customer,
        condition=args.condition or "good",
        description=args.description or "",
        provenance=args.provenance or "",
        on=optional_on(args),
    )


def _lot_reserve(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.change_reserve(
        store,
        args.actor,
        args.lot,
        reserve_cents=parse_money_cents(args.reserve),
        reason=args.reason,
        on=optional_on(args),
    )


def _lot_withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.withdraw_lot(
        store, args.actor, args.lot, reason=args.reason, on=optional_on(args)
    )


def _lot_hammer(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.hammer_lot(store, args.actor, args.lot, on=optional_on(args))


def _lot_collect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.collect_lot(
        store,
        args.actor,
        args.lot,
        collected_by=args.collected_by or "",
        on=optional_on(args),
    )


def _lot_return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.return_lot(
        store,
        args.actor,
        args.lot,
        returned_to=args.returned_to or "",
        on=optional_on(args),
    )


def _lot_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = auctions.list_lots(
        store,
        sale_ref=args.sale,
        status=args.status,
        category=args.category,
        on=optional_on(args),
    )
    return {"lots": rows, "count": len(rows)}


def _lot_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.show_lot(store, args.lot, on=optional_on(args))


def _bidder_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.register_bidder(
        store,
        args.actor,
        args.sale,
        name=args.name,
        paddle_number=args.paddle,
        customer_ref=args.customer,
        email=args.email or "",
        phone=args.phone or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _bidder_status(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.set_bidder_status(
        store,
        args.actor,
        args.bidder,
        args.status,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _bidder_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = auctions.list_bidders(
        store, sale_ref=args.sale, status=args.status, on=optional_on(args)
    )
    return {"bidders": rows, "count": len(rows)}


def _bidder_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.show_bidder(store, args.bidder, on=optional_on(args))


def _bid_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.place_bid(
        store,
        args.actor,
        args.lot,
        bidder_ref=args.bidder,
        amount_cents=parse_money_cents(args.amount) if args.amount else None,
        max_cents=parse_money_cents(args.max) if args.max else None,
        on=optional_on(args),
    )


def _bid_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = auctions.list_bids(store, lot_ref=args.lot)
    return {"bids": rows, "count": len(rows)}


def _payment_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.record_payment(
        store,
        args.actor,
        args.lot,
        amount_cents=parse_money_cents(args.amount),
        method=args.method or "bank_transfer",
        reference=args.reference or "",
        paid_on=parse_date(args.paid_on) if args.paid_on else None,
        on=optional_on(args),
    )


def _payment_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = auctions.list_payments(store, lot_ref=args.lot, sale_ref=args.sale)
    return {"payments": rows, "count": len(rows)}


def _payout_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.record_payout(
        store,
        args.actor,
        args.lot,
        method=args.method or "bank_transfer",
        reference=args.reference or "",
        paid_on=parse_date(args.paid_on) if args.paid_on else None,
        on=optional_on(args),
    )


def _payout_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = auctions.list_payouts(store, lot_ref=args.lot, sale_ref=args.sale)
    return {"payouts": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.due_list(
        store,
        on=optional_on(args),
        within_days=args.within_days if args.within_days is not None else 30,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return auctions.report(store, sale_ref=args.sale, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "auction", help="railwayana auction sales, lots and settlement"
    )
    sub = cmd.add_subparsers(dest="auction_command", required=True)

    increments = sub.add_parser("increments", help="show the bidding increment table")
    increments.set_defaults(handler=_increments)

    sale = sub.add_parser("sale-add", help="draft an auction sale")
    sale.add_argument("title")
    sale.add_argument("--venue", required=True)
    sale.add_argument("--sale-on", required=True)
    sale.add_argument("--buyer-premium", type=int, help="percent")
    sale.add_argument("--seller-commission", type=int, help="percent")
    sale.add_argument("--lot-fee", help="per sold lot, e.g. 2.00")
    sale.add_argument("--payment-due-days", type=int)
    sale.add_argument("--collection-due-days", type=int)
    sale.add_argument("--return-due-days", type=int)
    sale.add_argument("--notes")
    sale.add_argument("--on")
    sale.set_defaults(handler=_sale_add)

    terms = sub.add_parser("sale-terms", help="amend a draft sale's terms")
    terms.add_argument("sale")
    terms.add_argument("--title")
    terms.add_argument("--venue")
    terms.add_argument("--sale-on")
    terms.add_argument("--buyer-premium", type=int, help="percent")
    terms.add_argument("--seller-commission", type=int, help="percent")
    terms.add_argument("--lot-fee", help="per sold lot, e.g. 2.00")
    terms.add_argument("--payment-due-days", type=int)
    terms.add_argument("--collection-due-days", type=int)
    terms.add_argument("--return-due-days", type=int)
    terms.add_argument("--on")
    terms.set_defaults(handler=_sale_terms)

    for name, help_text, handler in (
        ("sale-catalogue", "freeze the catalogue and terms", _sale_catalogue),
        ("sale-open", "open a catalogued sale for bidding", _sale_open),
        ("sale-close", "close a sale (every lot hammered)", _sale_close),
        ("sale-settle", "settle a closed sale (all paid)", _sale_settle),
    ):
        parser = sub.add_parser(name, help=help_text)
        parser.add_argument("sale")
        parser.add_argument("--on")
        parser.set_defaults(handler=handler)

    cancel = sub.add_parser("sale-cancel", help="cancel a sale before it opens")
    cancel.add_argument("sale")
    cancel.add_argument("--reason", required=True)
    cancel.add_argument("--on")
    cancel.set_defaults(handler=_sale_cancel)

    slist = sub.add_parser("sale-list", help="list auction sales")
    slist.add_argument("--status")
    slist.add_argument("--on")
    slist.set_defaults(handler=_sale_list)

    sshow = sub.add_parser("sale-show", help="show a sale, lots and bidders")
    sshow.add_argument("sale")
    sshow.add_argument("--on")
    sshow.set_defaults(handler=_sale_show)

    lot = sub.add_parser("lot-add", help="consign a lot to a draft sale")
    lot.add_argument("sale")
    lot.add_argument("--title", required=True)
    lot.add_argument("--seller", required=True)
    lot.add_argument(
        "--category",
        required=True,
        help="nameplate, shedplate, sign, poster, timetable, model,"
        " book, photograph, ephemera or other",
    )
    lot.add_argument("--estimate-low", required=True, help="e.g. 400.00")
    lot.add_argument("--estimate-high", required=True, help="e.g. 600.00")
    lot.add_argument("--reserve", help="0 or omitted means no reserve")
    lot.add_argument("--lot-number", type=int)
    lot.add_argument("--seller-customer", help="billing customer code")
    lot.add_argument("--condition", help="mint, excellent, good, fair or poor")
    lot.add_argument("--description")
    lot.add_argument("--provenance")
    lot.add_argument("--on")
    lot.set_defaults(handler=_lot_add)

    reserve = sub.add_parser("lot-reserve", help="move a lot's reserve")
    reserve.add_argument("lot")
    reserve.add_argument("--reserve", required=True, help="e.g. 350.00")
    reserve.add_argument("--reason", required=True)
    reserve.add_argument("--on")
    reserve.set_defaults(handler=_lot_reserve)

    withdraw = sub.add_parser(
        "lot-withdraw", help="withdraw a lot before the sale opens"
    )
    withdraw.add_argument("lot")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--on")
    withdraw.set_defaults(handler=_lot_withdraw)

    hammer = sub.add_parser("lot-hammer", help="close a lot at its top bid or unsold")
    hammer.add_argument("lot")
    hammer.add_argument("--on")
    hammer.set_defaults(handler=_lot_hammer)

    collect = sub.add_parser("lot-collect", help="collect a sold lot (paid in full)")
    collect.add_argument("lot")
    collect.add_argument("--collected-by")
    collect.add_argument("--on")
    collect.set_defaults(handler=_lot_collect)

    ret = sub.add_parser("lot-return", help="return an unsold or withdrawn lot")
    ret.add_argument("lot")
    ret.add_argument("--returned-to")
    ret.add_argument("--on")
    ret.set_defaults(handler=_lot_return)

    llist = sub.add_parser("lot-list", help="list lots")
    llist.add_argument("--sale")
    llist.add_argument("--status")
    llist.add_argument("--category")
    llist.add_argument("--on")
    llist.set_defaults(handler=_lot_list)

    lshow = sub.add_parser("lot-show", help="show a lot, bids and payments")
    lshow.add_argument("lot")
    lshow.add_argument("--on")
    lshow.set_defaults(handler=_lot_show)

    bidder = sub.add_parser("bidder-add", help="register a bidder")
    bidder.add_argument("sale")
    bidder.add_argument("--name", required=True)
    bidder.add_argument("--paddle", type=int)
    bidder.add_argument("--customer", help="billing customer code")
    bidder.add_argument("--email")
    bidder.add_argument("--phone")
    bidder.add_argument("--notes")
    bidder.add_argument("--on")
    bidder.set_defaults(handler=_bidder_add)

    bstatus = sub.add_parser("bidder-status", help="suspend or reinstate a bidder")
    bstatus.add_argument("bidder")
    bstatus.add_argument("status", help="registered or suspended")
    bstatus.add_argument("--reason")
    bstatus.add_argument("--on")
    bstatus.set_defaults(handler=_bidder_status)

    blist = sub.add_parser("bidder-list", help="list bidders")
    blist.add_argument("--sale")
    blist.add_argument("--status")
    blist.add_argument("--on")
    blist.set_defaults(handler=_bidder_list)

    bshow = sub.add_parser("bidder-show", help="show a bidder and lots won")
    bshow.add_argument("bidder")
    bshow.add_argument("--on")
    bshow.set_defaults(handler=_bidder_show)

    bid = sub.add_parser("bid-add", help="bid: --amount floor, --max absentee ceiling")
    bid.add_argument("lot")
    bid.add_argument("--bidder", required=True)
    bid.add_argument("--amount", help="floor bid, e.g. 420.00")
    bid.add_argument("--max", help="absentee maximum, e.g. 500.00")
    bid.add_argument("--on")
    bid.set_defaults(handler=_bid_add)

    bidlist = sub.add_parser("bid-list", help="list bids (ceilings hidden)")
    bidlist.add_argument("--lot")
    bidlist.set_defaults(handler=_bid_list)

    payment = sub.add_parser("payment-add", help="take a buyer's payment")
    payment.add_argument("lot")
    payment.add_argument("--amount", required=True, help="e.g. 483.00")
    payment.add_argument("--method", help="bank_transfer, card, cash, cheque or other")
    payment.add_argument("--reference")
    payment.add_argument("--paid-on")
    payment.add_argument("--on")
    payment.set_defaults(handler=_payment_add)

    paylist = sub.add_parser("payment-list", help="list buyer payments")
    paylist.add_argument("--lot")
    paylist.add_argument("--sale")
    paylist.set_defaults(handler=_payment_list)

    payout = sub.add_parser(
        "payout-add", help="pay a seller (second person, buyer paid)"
    )
    payout.add_argument("lot")
    payout.add_argument("--method", help="bank_transfer, card, cash, cheque or other")
    payout.add_argument("--reference")
    payout.add_argument("--paid-on")
    payout.add_argument("--on")
    payout.set_defaults(handler=_payout_add)

    polist = sub.add_parser("payout-list", help="list seller payouts")
    polist.add_argument("--lot")
    polist.add_argument("--sale")
    polist.set_defaults(handler=_payout_list)

    due = sub.add_parser(
        "due", help="overdue payments, collections, returns and payouts"
    )
    due.add_argument("--within-days", type=int)
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser(
        "report", help="settlement summary (one sale or the whole book)"
    )
    report.add_argument("--sale")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
