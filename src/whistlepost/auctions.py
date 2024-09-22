"""Railwayana auctions: sales, lots, proxy bidding and settlement.

The railway sells donated and consigned railwayana -- nameplates,
shedplates, signs, posters, models, books and ephemera -- at
fundraising auction sales.  A *sale* is drafted with its terms
(buyer premium percent, seller commission percent, a per-lot fee
charged on sold lots, and the payment / collection / return
deadlines in days), lots are consigned to it by sellers, and
cataloguing the sale freezes the terms and the catalogue: after
that, lots may only be withdrawn (before the sale opens) and a
reserve may only be moved by a second person, never by whoever
catalogued the sale.  A sale runs ``draft -> catalogued -> open ->
closed -> settled``, or is cancelled before it opens, which
withdraws every lot still in it.

A *lot* carries a seller (a name, optionally linked to a billing
customer), a category, condition and provenance, an estimate
range and a reserve (0 means no reserve; a reserve may not pass
the estimate high).  Lot numbers are unique within a sale and a
withdrawn lot keeps its number, so the printed catalogue never
renumbers.  Lots run ``consigned -> catalogued -> sold / unsold``
or ``withdrawn`` before the sale opens; once the sale is open a
lot changes only by bidding and the hammer.

Bidders register for a sale with a unique paddle number,
optionally linked to a billing customer (one paddle per customer
per sale).  A seller may not bid on their own lot, by customer
link or by name.  Bidding follows a published increment table by
price band.  The opening price is half the estimate low (at
least $1.00); bidding may start below the reserve, and the
reserve decides only at the hammer.  A bid is either a floor bid
(an amount, which is also its ceiling), an absentee bid (a
maximum only, entered at the lowest amount that leads), or both
(an opening amount with a higher ceiling).  Ceilings are genuine
proxy bids: when a bid meets a standing ceiling, the ceiling
holder auto-raises by one increment over the challenger's
ceiling, capped at their own maximum, and a challenger who beats
a ceiling leads at one increment over that ceiling (or their own
higher floor bid).  Ties go to the earlier ceiling.  Every
standing change is a bid row -- floor, absentee or proxy -- but
ceilings themselves are never shown in views; only the standing
amount is public.  The leading bidder may raise their ceiling
without bidding against themselves.

The hammer closes a lot: sold when the top bid meets the reserve,
otherwise unsold.  The money split is frozen at the hammer to the
cent -- buyer premium and seller commission are percents of the
hammer rounded half-up, the per-lot fee is capped so proceeds
never go below zero, the buyer owes hammer plus premium and the
seller is owed hammer less commission and fee.  A sale cannot
close while catalogued lots remain unhammered.

Money runs on its own ledger, not the invoice system.  Buyers pay
in part or in full but never overpay; a lot is collected only
once paid in full.  Seller payouts are for the frozen proceeds,
only after the buyer has paid in full and the sale has closed,
and never recorded by whoever closed the sale -- money out needs
a second person.  Unsold and withdrawn lots are tracked back to
their sellers.  Settling a sale is reconciliation: every buyer
paid, every seller paid out.  Overdue payment, collection and
return, payouts ready to make and sales due to open are derived
for the due list; the report is the settlement summary.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import get_customer
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import (
    format_money,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int

CATEGORIES = (
    "nameplate",
    "shedplate",
    "sign",
    "poster",
    "timetable",
    "model",
    "book",
    "photograph",
    "ephemera",
    "other",
)
CONDITIONS = ("mint", "excellent", "good", "fair", "poor")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "other")
BID_KINDS = ("floor", "absentee", "proxy")
SALE_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("catalogued", "cancelled"),
    "catalogued": ("open", "cancelled"),
    "open": ("closed",),
    "closed": ("settled",),
    "settled": (),
    "cancelled": (),
}
LOT_STATUSES: dict[str, tuple[str, ...]] = {
    "consigned": ("catalogued", "withdrawn"),
    "catalogued": ("sold", "unsold", "withdrawn"),
    "sold": (),
    "unsold": (),
    "withdrawn": (),
}
BIDDER_STATUSES: dict[str, tuple[str, ...]] = {
    "registered": ("suspended",),
    "suspended": ("registered",),
}
# Minimum increment by standing-price band: (band floor in cents,
# increment in cents), checked from the top band down.
INCREMENT_BANDS: tuple[tuple[int, int], ...] = (
    (250_000, 25_000),
    (100_000, 10_000),
    (50_000, 5_000),
    (25_000, 2_500),
    (10_000, 1_000),
    (5_000, 500),
    (1_000, 250),
    (0, 100),
)
DEFAULT_BUYER_PREMIUM_PERCENT = 15
DEFAULT_SELLER_COMMISSION_PERCENT = 10
DEFAULT_PAYMENT_DUE_DAYS = 7
DEFAULT_COLLECTION_DUE_DAYS = 14
DEFAULT_RETURN_DUE_DAYS = 21
MAX_PERCENT = 50
MAX_LOT_FEE_CENTS = 100_000
MAX_MONEY_CENTS = 1_000_000_000


def minimum_increment_cents(standing_cents: int) -> int:
    """The least a new bid must add over a standing price."""
    for floor, increment in INCREMENT_BANDS:
        if standing_cents >= floor:
            return increment
    return INCREMENT_BANDS[-1][1]


def increment_table() -> dict[str, Any]:
    """The published increment bands, for the catalogue."""
    bands = []
    ascending = list(reversed(INCREMENT_BANDS))
    for index, (floor, increment) in enumerate(ascending):
        ceiling = ascending[index + 1][0] - 1 if index + 1 < len(ascending) else None
        bands.append(
            {
                "from_cents": floor,
                "from": format_money(floor),
                "to_cents": ceiling,
                "to": format_money(ceiling) if ceiling is not None else None,
                "increment_cents": increment,
                "increment": format_money(increment),
            }
        )
    return {"bands": bands}


def opening_price_cents(estimate_low_cents: int) -> int:
    """First-bid floor: half the estimate low, at least $1.00."""
    return max(100, (estimate_low_cents + 1) // 2)


def percent_of_cents(amount_cents: int, percent: int) -> int:
    """A percent of an amount, rounded half-up to the cent."""
    return (amount_cents * percent + 50) // 100


def split_hammer(
    hammer_cents: int,
    *,
    buyer_premium_percent: int,
    seller_commission_percent: int,
    lot_fee_cents: int,
) -> dict[str, int]:
    """Freeze the money split of a hammer price, to the cent.

    The per-lot fee is capped at what is left after commission,
    so seller proceeds never go below zero on a cheap lot.
    """
    premium = percent_of_cents(hammer_cents, buyer_premium_percent)
    commission = percent_of_cents(hammer_cents, seller_commission_percent)
    fee = min(lot_fee_cents, hammer_cents - commission)
    return {
        "hammer_cents": hammer_cents,
        "premium_cents": premium,
        "commission_cents": commission,
        "fee_cents": fee,
        "buyer_total_cents": hammer_cents + premium,
        "seller_proceeds_cents": hammer_cents - commission - fee,
    }


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_sale(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "auctions_sales", ref, "auction sale")


def get_lot(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "auctions_lots", ref, "auction lot")


def get_bidder(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "auctions_bidders", ref, "bidder")


def _parse_stored(text: Any) -> date:
    return date.fromisoformat(str(text))


def _customer_code(store: Store, customer_id: Any) -> str | None:
    if customer_id is None:
        return None
    return str(get_customer(store, int(customer_id))["code"])


def _resolve_customer(store: Store, ref: Ref | None, *, what: str) -> int | None:
    if ref is None:
        return None
    customer = get_customer(store, ref)
    if customer["status"] != "active":
        raise ConflictError(
            f"customer {customer['code']} is blocked and cannot be" f" linked as {what}"
        )
    return int(customer["id"])


def _sale_lots(store: Store, sale_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM auctions_lots WHERE sale_id = ?" " ORDER BY lot_number, id",
        (sale_id,),
    )


def _lot_bids(store: Store, lot_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM auctions_bids WHERE lot_id = ? ORDER BY id",
        (lot_id,),
    )


def _top_bid(store: Store, lot_id: int) -> dict[str, Any] | None:
    """The standing bid: the latest bid row, proxy rows included."""
    return store.one(
        "SELECT * FROM auctions_bids WHERE lot_id = ?" " ORDER BY id DESC LIMIT 1",
        (lot_id,),
    )


def _bidder_ceiling(store: Store, lot_id: int, bidder_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(MAX(max_cents), 0) AS ceiling"
        " FROM auctions_bids WHERE lot_id = ? AND bidder_id = ?",
        (lot_id, bidder_id),
    )
    return int(row["ceiling"]) if row else 0


def _lot_paid_cents(store: Store, lot_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM auctions_payments WHERE lot_id = ?",
        (lot_id,),
    )
    return int(row["total"]) if row else 0


def _payout_row(store: Store, lot_id: int) -> dict[str, Any] | None:
    return store.one("SELECT * FROM auctions_payouts WHERE lot_id = ?", (lot_id,))


def _due_on(sale: dict[str, Any], days_column: str) -> date | None:
    if not sale["closed_on"]:
        return None
    return _parse_stored(sale["closed_on"]) + timedelta(days=int(sale[days_column]))


def _due_iso(sale: dict[str, Any], days_column: str) -> str | None:
    due = _due_on(sale, days_column)
    return due.isoformat() if due is not None else None


def _next_minimum_cents(store: Store, lot: dict[str, Any]) -> int:
    top = _top_bid(store, int(lot["id"]))
    if top is None:
        return opening_price_cents(int(lot["estimate_low_cents"]))
    standing = int(top["amount_cents"])
    return standing + minimum_increment_cents(standing)


def _sale_money(store: Store, sale: dict[str, Any]) -> dict[str, int]:
    lots = _sale_lots(store, int(sale["id"]))
    sold = [lot for lot in lots if lot["status"] == "sold"]
    paid = sum(_lot_paid_cents(store, int(lot["id"])) for lot in sold)
    buyer_total = sum(int(lot["buyer_total_cents"] or 0) for lot in sold)
    payouts = store.one(
        "SELECT COALESCE(SUM(p.amount_cents), 0) AS total"
        " FROM auctions_payouts p"
        " JOIN auctions_lots l ON l.id = p.lot_id WHERE l.sale_id = ?",
        (sale["id"],),
    )
    proceeds = sum(int(lot["seller_proceeds_cents"] or 0) for lot in sold)
    paid_out = int(payouts["total"]) if payouts else 0
    return {
        "hammer_cents": sum(int(lot["hammer_cents"] or 0) for lot in sold),
        "premium_cents": sum(int(lot["premium_cents"] or 0) for lot in sold),
        "commission_cents": sum(int(lot["commission_cents"] or 0) for lot in sold),
        "fee_cents": sum(int(lot["fee_cents"] or 0) for lot in sold),
        "buyer_total_cents": buyer_total,
        "paid_cents": paid,
        "outstanding_cents": buyer_total - paid,
        "proceeds_cents": proceeds,
        "paid_out_cents": paid_out,
        "payout_outstanding_cents": proceeds - paid_out,
    }


def _sell_through_percent(sold: int, unsold: int) -> float:
    offered = sold + unsold
    if not offered:
        return 0.0
    return round(100.0 * sold / offered, 1)


def _sale_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = False
) -> dict[str, Any]:
    lots = _sale_lots(store, int(row["id"]))
    by_status: dict[str, int] = {}
    for lot in lots:
        status = str(lot["status"])
        by_status[status] = by_status.get(status, 0) + 1
    money = _sale_money(store, row)
    bidders = store.one(
        "SELECT COUNT(*) AS n FROM auctions_bidders WHERE sale_id = ?",
        (row["id"],),
    )
    offered = [lot for lot in lots if lot["status"] in ("catalogued", "sold", "unsold")]
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "venue": row["venue"],
        "sale_on": row["sale_on"],
        "status": row["status"],
        "buyer_premium_percent": row["buyer_premium_percent"],
        "seller_commission_percent": row["seller_commission_percent"],
        "lot_fee_cents": row["lot_fee_cents"],
        "lot_fee": format_money(int(row["lot_fee_cents"])),
        "payment_due_days": row["payment_due_days"],
        "collection_due_days": row["collection_due_days"],
        "return_due_days": row["return_due_days"],
        "catalogued_on": row["catalogued_on"],
        "catalogued_by": row["catalogued_by"],
        "opened_on": row["opened_on"],
        "closed_on": row["closed_on"],
        "closed_by": row["closed_by"],
        "settled_on": row["settled_on"],
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"],
        "payment_due_on": _due_iso(row, "payment_due_days"),
        "collection_due_on": _due_iso(row, "collection_due_days"),
        "return_due_on": _due_iso(row, "return_due_days"),
        "lots": len(lots),
        "lots_by_status": by_status,
        "bidders": int(bidders["n"]) if bidders else 0,
        "estimate_low_cents": sum(int(lot["estimate_low_cents"]) for lot in offered),
        "estimate_high_cents": sum(int(lot["estimate_high_cents"]) for lot in offered),
        "sell_through_percent": _sell_through_percent(
            by_status.get("sold", 0), by_status.get("unsold", 0)
        ),
        "hammer_cents": money["hammer_cents"],
        "hammer": format_money(money["hammer_cents"]),
        "premium_cents": money["premium_cents"],
        "commission_cents": money["commission_cents"],
        "fee_cents": money["fee_cents"],
        "buyer_total_cents": money["buyer_total_cents"],
        "paid_cents": money["paid_cents"],
        "outstanding_cents": money["outstanding_cents"],
        "outstanding": format_money(money["outstanding_cents"]),
        "proceeds_cents": money["proceeds_cents"],
        "paid_out_cents": money["paid_out_cents"],
        "payout_outstanding_cents": money["payout_outstanding_cents"],
        "notes": row["notes"],
    }
    if detail:
        view["lot_list"] = [_lot_view(store, lot, on) for lot in lots]
        view["bidder_list"] = [
            _bidder_view(store, bidder, on)
            for bidder in store.all(
                "SELECT * FROM auctions_bidders WHERE sale_id = ?"
                " ORDER BY paddle_number, id",
                (row["id"],),
            )
        ]
    return view


def _lot_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = False
) -> dict[str, Any]:
    sale = get_sale(store, int(row["sale_id"]))
    top = _top_bid(store, int(row["id"]))
    standing_bidder = (
        get_bidder(store, int(top["bidder_id"])) if top is not None else None
    )
    buyer = (
        get_bidder(store, int(row["buyer_bidder_id"]))
        if row["buyer_bidder_id"] is not None
        else None
    )
    paid = _lot_paid_cents(store, int(row["id"]))
    buyer_total = int(row["buyer_total_cents"] or 0)
    balance = buyer_total - paid if row["status"] == "sold" else 0
    payment_due = _due_on(sale, "payment_due_days")
    if row["status"] != "sold":
        payment_status = "not_sold"
    elif balance <= 0:
        payment_status = "paid"
    elif paid > 0:
        payment_status = "part_paid"
    else:
        payment_status = "unpaid"
    payout = _payout_row(store, int(row["id"]))
    standing = int(top["amount_cents"]) if top is not None else None
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "sale": sale["code"],
        "sale_status": sale["status"],
        "lot_number": row["lot_number"],
        "title": row["title"],
        "category": row["category"],
        "description": row["description"],
        "condition": row["condition"],
        "provenance": row["provenance"],
        "seller_name": row["seller_name"],
        "seller_customer": _customer_code(store, row["seller_customer_id"]),
        "estimate_low_cents": row["estimate_low_cents"],
        "estimate_low": format_money(int(row["estimate_low_cents"])),
        "estimate_high_cents": row["estimate_high_cents"],
        "estimate_high": format_money(int(row["estimate_high_cents"])),
        "reserve_cents": row["reserve_cents"],
        "reserve": format_money(int(row["reserve_cents"])),
        "opening_cents": opening_price_cents(int(row["estimate_low_cents"])),
        "status": row["status"],
        "bid_count": len(_lot_bids(store, int(row["id"]))),
        "standing_cents": standing,
        "standing": format_money(standing) if standing is not None else None,
        "standing_bidder": standing_bidder["code"] if standing_bidder else None,
        "standing_paddle": (
            standing_bidder["paddle_number"] if standing_bidder else None
        ),
        "next_minimum_cents": (
            _next_minimum_cents(store, row) if row["status"] == "catalogued" else None
        ),
        "reserve_met": (standing is not None and standing >= int(row["reserve_cents"])),
        "hammer_cents": row["hammer_cents"],
        "hammer": (
            format_money(int(row["hammer_cents"]))
            if row["hammer_cents"] is not None
            else None
        ),
        "buyer": buyer["code"] if buyer else None,
        "buyer_paddle": buyer["paddle_number"] if buyer else None,
        "buyer_name": buyer["name"] if buyer else None,
        "premium_cents": row["premium_cents"],
        "commission_cents": row["commission_cents"],
        "fee_cents": row["fee_cents"],
        "buyer_total_cents": row["buyer_total_cents"],
        "buyer_total": (
            format_money(buyer_total) if row["buyer_total_cents"] is not None else None
        ),
        "seller_proceeds_cents": row["seller_proceeds_cents"],
        "paid_cents": paid,
        "balance_cents": balance,
        "payment_status": payment_status,
        "payment_due_on": payment_due.isoformat() if payment_due else None,
        "payment_overdue": bool(
            balance > 0 and payment_due is not None and payment_due < on
        ),
        "hammered_on": row["hammered_on"],
        "collected_on": row["collected_on"],
        "collected_by": row["collected_by"],
        "returned_on": row["returned_on"],
        "returned_to": row["returned_to"],
        "withdrawn_on": row["withdrawn_on"],
        "withdrawn_reason": row["withdrawn_reason"],
        "paid_out": payout is not None,
        "payout_cents": (int(payout["amount_cents"]) if payout is not None else None),
        "payout_on": payout["paid_on"] if payout is not None else None,
    }
    if detail:
        view["bids"] = [
            _bid_view(store, bid) for bid in _lot_bids(store, int(row["id"]))
        ]
        view["payments"] = [
            _payment_view(store, payment)
            for payment in store.all(
                "SELECT * FROM auctions_payments WHERE lot_id = ?"
                " ORDER BY paid_on, id",
                (row["id"],),
            )
        ]
        view["payout"] = _payout_view(store, payout) if payout else None
    return view


def _bidder_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = False
) -> dict[str, Any]:
    sale = get_sale(store, int(row["sale_id"]))
    won = store.all(
        "SELECT * FROM auctions_lots WHERE buyer_bidder_id = ?"
        " AND status = 'sold' ORDER BY lot_number, id",
        (row["id"],),
    )
    buyer_total = sum(int(lot["buyer_total_cents"] or 0) for lot in won)
    paid = sum(_lot_paid_cents(store, int(lot["id"])) for lot in won)
    leading = []
    for lot in _sale_lots(store, int(row["sale_id"])):
        if lot["status"] != "catalogued":
            continue
        top = _top_bid(store, int(lot["id"]))
        if top is not None and int(top["bidder_id"]) == int(row["id"]):
            leading.append(str(lot["code"]))
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "sale": sale["code"],
        "paddle_number": row["paddle_number"],
        "name": row["name"],
        "customer": _customer_code(store, row["customer_id"]),
        "email": row["email"],
        "phone": row["phone"],
        "status": row["status"],
        "registered_on": row["registered_on"],
        "leading_lots": leading,
        "lots_won": len(won),
        "hammer_cents": sum(int(lot["hammer_cents"] or 0) for lot in won),
        "buyer_total_cents": buyer_total,
        "paid_cents": paid,
        "outstanding_cents": buyer_total - paid,
        "outstanding": format_money(buyer_total - paid),
        "lots_collected": sum(1 for lot in won if lot["collected_on"]),
        "notes": row["notes"],
    }
    if detail:
        view["won_lots"] = [_lot_view(store, lot, on) for lot in won]
    return view


def _bid_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    lot = get_lot(store, int(row["lot_id"]))
    bidder = get_bidder(store, int(row["bidder_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "lot": lot["code"],
        "lot_number": lot["lot_number"],
        "bidder": bidder["code"],
        "paddle_number": bidder["paddle_number"],
        "bidder_name": bidder["name"],
        "kind": row["kind"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "placed_on": row["placed_on"],
    }


def _payment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    lot = get_lot(store, int(row["lot_id"]))
    buyer = (
        get_bidder(store, int(lot["buyer_bidder_id"]))
        if lot["buyer_bidder_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "lot": lot["code"],
        "lot_number": lot["lot_number"],
        "buyer": buyer["code"] if buyer else None,
        "buyer_paddle": buyer["paddle_number"] if buyer else None,
        "buyer_name": buyer["name"] if buyer else None,
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "paid_on": row["paid_on"],
        "method": row["method"],
        "reference": row["reference"],
    }


def _payout_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    lot = get_lot(store, int(row["lot_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "lot": lot["code"],
        "lot_number": lot["lot_number"],
        "seller_name": lot["seller_name"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "paid_on": row["paid_on"],
        "method": row["method"],
        "reference": row["reference"],
    }


def _check_terms(
    buyer_premium_percent: int,
    seller_commission_percent: int,
    lot_fee_cents: int,
    payment_due_days: int,
    collection_due_days: int,
    return_due_days: int,
) -> None:
    require_int_range(
        buyer_premium_percent,
        what="buyer premium percent",
        low=0,
        high=MAX_PERCENT,
    )
    require_int_range(
        seller_commission_percent,
        what="seller commission percent",
        low=0,
        high=MAX_PERCENT,
    )
    require_int_range(lot_fee_cents, what="lot fee", low=0, high=MAX_LOT_FEE_CENTS)
    require_int_range(payment_due_days, what="payment due days", low=1, high=90)
    require_int_range(collection_due_days, what="collection due days", low=1, high=180)
    require_int_range(return_due_days, what="return due days", low=1, high=180)


def create_sale(
    store: Store,
    actor: str | None,
    *,
    title: str,
    venue: str,
    sale_on: date,
    buyer_premium_percent: int = DEFAULT_BUYER_PREMIUM_PERCENT,
    seller_commission_percent: int = DEFAULT_SELLER_COMMISSION_PERCENT,
    lot_fee_cents: int = 0,
    payment_due_days: int = DEFAULT_PAYMENT_DUE_DAYS,
    collection_due_days: int = DEFAULT_COLLECTION_DUE_DAYS,
    return_due_days: int = DEFAULT_RETURN_DUE_DAYS,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Draft a sale with its terms; terms freeze at cataloguing."""
    actor = require_actor(actor)
    title = require_text(title, what="sale title", max_len=160)
    venue = require_text(venue, what="sale venue", max_len=160)
    _check_terms(
        buyer_premium_percent,
        seller_commission_percent,
        lot_fee_cents,
        payment_due_days,
        collection_due_days,
        return_due_days,
    )
    on = on or date.today()
    if sale_on < on:
        raise ValidationError("a sale cannot be drafted for a past date")
    with store.write():
        code = next_code(store, "auctions_sales", "AUC")
        sale_id = store.execute(
            "INSERT INTO auctions_sales (code, title, venue, sale_on,"
            " status, buyer_premium_percent,"
            " seller_commission_percent, lot_fee_cents,"
            " payment_due_days, collection_due_days, return_due_days,"
            " notes, created_at)"
            " VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                title,
                venue,
                sale_on.isoformat(),
                buyer_premium_percent,
                seller_commission_percent,
                lot_fee_cents,
                payment_due_days,
                collection_due_days,
                return_due_days,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "auction.sale.create",
            "auctions_sales",
            sale_id,
            {"code": code, "sale_on": sale_on.isoformat()},
        )
        return _sale_view(store, get_sale(store, sale_id), on)


def update_sale_terms(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    title: str | None = None,
    venue: str | None = None,
    sale_on: date | None = None,
    buyer_premium_percent: int | None = None,
    seller_commission_percent: int | None = None,
    lot_fee_cents: int | None = None,
    payment_due_days: int | None = None,
    collection_due_days: int | None = None,
    return_due_days: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Amend a draft sale; catalogued terms are frozen for good."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        if sale["status"] != "draft":
            raise ConflictError(
                f"sale {sale['code']} is {sale['status']}; its terms"
                " froze when it was catalogued"
            )
        new_title = (
            require_text(title, what="sale title", max_len=160)
            if title is not None
            else str(sale["title"])
        )
        new_venue = (
            require_text(venue, what="sale venue", max_len=160)
            if venue is not None
            else str(sale["venue"])
        )
        new_sale_on = sale_on or _parse_stored(sale["sale_on"])
        if new_sale_on < on:
            raise ValidationError("a sale cannot move to a past date")
        terms = {
            "buyer_premium_percent": (
                buyer_premium_percent
                if buyer_premium_percent is not None
                else int(sale["buyer_premium_percent"])
            ),
            "seller_commission_percent": (
                seller_commission_percent
                if seller_commission_percent is not None
                else int(sale["seller_commission_percent"])
            ),
            "lot_fee_cents": (
                lot_fee_cents
                if lot_fee_cents is not None
                else int(sale["lot_fee_cents"])
            ),
            "payment_due_days": (
                payment_due_days
                if payment_due_days is not None
                else int(sale["payment_due_days"])
            ),
            "collection_due_days": (
                collection_due_days
                if collection_due_days is not None
                else int(sale["collection_due_days"])
            ),
            "return_due_days": (
                return_due_days
                if return_due_days is not None
                else int(sale["return_due_days"])
            ),
        }
        _check_terms(
            terms["buyer_premium_percent"],
            terms["seller_commission_percent"],
            terms["lot_fee_cents"],
            terms["payment_due_days"],
            terms["collection_due_days"],
            terms["return_due_days"],
        )
        store.execute(
            "UPDATE auctions_sales SET title = ?, venue = ?,"
            " sale_on = ?, buyer_premium_percent = ?,"
            " seller_commission_percent = ?, lot_fee_cents = ?,"
            " payment_due_days = ?, collection_due_days = ?,"
            " return_due_days = ? WHERE id = ?",
            (
                new_title,
                new_venue,
                new_sale_on.isoformat(),
                terms["buyer_premium_percent"],
                terms["seller_commission_percent"],
                terms["lot_fee_cents"],
                terms["payment_due_days"],
                terms["collection_due_days"],
                terms["return_due_days"],
                sale["id"],
            ),
        )
        store.audit(
            actor,
            "auction.sale.terms",
            "auctions_sales",
            int(sale["id"]),
            {"code": sale["code"], **terms},
        )
        return _sale_view(store, get_sale(store, int(sale["id"])), on)


def catalogue_sale(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Freeze the catalogue: every consigned lot is catalogued."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        check_transition(
            "auction sale", str(sale["status"]), "catalogued", SALE_STATUSES
        )
        lots = [
            lot
            for lot in _sale_lots(store, int(sale["id"]))
            if lot["status"] == "consigned"
        ]
        if not lots:
            raise ConflictError(
                f"sale {sale['code']} has no consigned lots to catalogue"
            )
        for lot in lots:
            store.execute(
                "UPDATE auctions_lots SET status = 'catalogued'" " WHERE id = ?",
                (lot["id"],),
            )
        store.execute(
            "UPDATE auctions_sales SET status = 'catalogued',"
            " catalogued_on = ?, catalogued_by = ? WHERE id = ?",
            (on.isoformat(), actor, sale["id"]),
        )
        store.audit(
            actor,
            "auction.sale.catalogue",
            "auctions_sales",
            int(sale["id"]),
            {"code": sale["code"], "lots": len(lots)},
        )
        return _sale_view(store, get_sale(store, int(sale["id"])), on)


def open_sale(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Open a catalogued sale for bidding."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        check_transition("auction sale", str(sale["status"]), "open", SALE_STATUSES)
        if sale["catalogued_on"] and on < _parse_stored(sale["catalogued_on"]):
            raise ValidationError("a sale cannot open before it was catalogued")
        catalogued = [
            lot
            for lot in _sale_lots(store, int(sale["id"]))
            if lot["status"] == "catalogued"
        ]
        if not catalogued:
            raise ConflictError(
                f"sale {sale['code']} has no catalogued lots left to sell"
            )
        store.execute(
            "UPDATE auctions_sales SET status = 'open', opened_on = ?" " WHERE id = ?",
            (on.isoformat(), sale["id"]),
        )
        store.audit(
            actor,
            "auction.sale.open",
            "auctions_sales",
            int(sale["id"]),
            {"code": sale["code"], "lots": len(catalogued)},
        )
        return _sale_view(store, get_sale(store, int(sale["id"])), on)


def close_sale(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Close an open sale; every catalogued lot must be hammered."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        check_transition("auction sale", str(sale["status"]), "closed", SALE_STATUSES)
        if sale["opened_on"] and on < _parse_stored(sale["opened_on"]):
            raise ValidationError("a sale cannot close before it opened")
        unhammered = [
            lot
            for lot in _sale_lots(store, int(sale["id"]))
            if lot["status"] == "catalogued"
        ]
        if unhammered:
            numbers = ", ".join(str(lot["lot_number"]) for lot in unhammered[:10])
            raise ConflictError(
                f"sale {sale['code']} still has {len(unhammered)}"
                f" unhammered lot(s) ({numbers}); hammer every lot"
                " before closing"
            )
        store.execute(
            "UPDATE auctions_sales SET status = 'closed',"
            " closed_on = ?, closed_by = ? WHERE id = ?",
            (on.isoformat(), actor, sale["id"]),
        )
        store.audit(
            actor,
            "auction.sale.close",
            "auctions_sales",
            int(sale["id"]),
            {"code": sale["code"]},
        )
        return _sale_view(store, get_sale(store, int(sale["id"])), on)


def settle_sale(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Settle a closed sale once buyers and sellers are all paid."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        check_transition("auction sale", str(sale["status"]), "settled", SALE_STATUSES)
        if sale["closed_on"] and on < _parse_stored(sale["closed_on"]):
            raise ValidationError("a sale cannot settle before it closed")
        blockers = []
        for lot in _sale_lots(store, int(sale["id"])):
            if lot["status"] != "sold":
                continue
            balance = int(lot["buyer_total_cents"] or 0) - _lot_paid_cents(
                store, int(lot["id"])
            )
            if balance > 0:
                blockers.append(
                    f"lot {lot['lot_number']} buyer owes" f" {format_money(balance)}"
                )
            elif _payout_row(store, int(lot["id"])) is None:
                blockers.append(f"lot {lot['lot_number']} seller payout outstanding")
        if blockers:
            raise ConflictError(
                f"sale {sale['code']} cannot settle: " + "; ".join(blockers[:10])
            )
        store.execute(
            "UPDATE auctions_sales SET status = 'settled',"
            " settled_on = ? WHERE id = ?",
            (on.isoformat(), sale["id"]),
        )
        store.audit(
            actor,
            "auction.sale.settle",
            "auctions_sales",
            int(sale["id"]),
            {"code": sale["code"]},
        )
        return _sale_view(store, get_sale(store, int(sale["id"])), on)


def cancel_sale(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Cancel a draft or catalogued sale, withdrawing its lots."""
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        check_transition(
            "auction sale", str(sale["status"]), "cancelled", SALE_STATUSES
        )
        withdrawn = 0
        for lot in _sale_lots(store, int(sale["id"])):
            if lot["status"] in ("consigned", "catalogued"):
                store.execute(
                    "UPDATE auctions_lots SET status = 'withdrawn',"
                    " withdrawn_on = ?, withdrawn_reason = ?"
                    " WHERE id = ?",
                    (on.isoformat(), f"sale cancelled: {reason}", lot["id"]),
                )
                withdrawn += 1
        store.execute(
            "UPDATE auctions_sales SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ? WHERE id = ?",
            (on.isoformat(), reason, sale["id"]),
        )
        store.audit(
            actor,
            "auction.sale.cancel",
            "auctions_sales",
            int(sale["id"]),
            {"code": sale["code"], "reason": reason, "withdrawn": withdrawn},
        )
        return _sale_view(store, get_sale(store, int(sale["id"])), on)


def list_sales(
    store: Store,
    *,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(SALE_STATUSES), "sale status")
    on = on or date.today()
    return [
        _sale_view(store, row, on)
        for row in store.all("SELECT * FROM auctions_sales ORDER BY sale_on, id")
        if status is None or row["status"] == status
    ]


def show_sale(store: Store, sale_ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _sale_view(store, get_sale(store, sale_ref), on, detail=True)


def consign_lot(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    title: str,
    seller_name: str,
    category: str,
    estimate_low_cents: int,
    estimate_high_cents: int,
    reserve_cents: int = 0,
    lot_number: int | None = None,
    seller_customer_ref: Ref | None = None,
    condition: str = "good",
    description: str = "",
    provenance: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Consign a lot to a draft sale."""
    actor = require_actor(actor)
    title = require_text(title, what="lot title", max_len=200)
    seller_name = require_text(seller_name, what="seller name", max_len=160)
    require_choice(category, CATEGORIES, "lot category")
    require_choice(condition, CONDITIONS, "lot condition")
    require_int_range(
        estimate_low_cents,
        what="estimate low",
        low=100,
        high=MAX_MONEY_CENTS,
    )
    require_int_range(
        estimate_high_cents,
        what="estimate high",
        low=100,
        high=MAX_MONEY_CENTS,
    )
    require_int_range(reserve_cents, what="reserve", low=0, high=MAX_MONEY_CENTS)
    if estimate_high_cents < estimate_low_cents:
        raise ValidationError("estimate high is below estimate low")
    if reserve_cents > estimate_high_cents:
        raise ValidationError(
            "reserve is above the estimate high; a reserve the"
            " catalogue does not expect to reach is not a reserve"
        )
    if lot_number is not None:
        require_int_range(lot_number, what="lot number", low=1, high=9999)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        if sale["status"] != "draft":
            raise ConflictError(
                f"sale {sale['code']} is {sale['status']}; lots are"
                " consigned only while a sale is in draft"
            )
        customer_id = _resolve_customer(store, seller_customer_ref, what="a seller")
        existing = _sale_lots(store, int(sale["id"]))
        if lot_number is None:
            lot_number = (
                max((int(lot["lot_number"]) for lot in existing), default=0) + 1
            )
        elif any(int(lot["lot_number"]) == lot_number for lot in existing):
            raise ConflictError(
                f"sale {sale['code']} already has lot number {lot_number}"
            )
        code = next_code(store, "auctions_lots", "LOT")
        lot_id = store.execute(
            "INSERT INTO auctions_lots (code, sale_id, lot_number,"
            " title, category, description, condition, provenance,"
            " seller_name, seller_customer_id, estimate_low_cents,"
            " estimate_high_cents, reserve_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'consigned', ?)",
            (
                code,
                sale["id"],
                lot_number,
                title,
                category,
                description.strip()[:500],
                condition,
                provenance.strip()[:500],
                seller_name,
                customer_id,
                estimate_low_cents,
                estimate_high_cents,
                reserve_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "auction.lot.consign",
            "auctions_lots",
            lot_id,
            {
                "code": code,
                "sale": sale["code"],
                "lot_number": lot_number,
                "category": category,
            },
        )
        return _lot_view(store, get_lot(store, lot_id), on)


def change_reserve(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    reserve_cents: int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Move a reserve before the sale opens.

    Once the sale is catalogued the reserve is part of the printed
    deal with the seller, so only a second person -- never whoever
    catalogued the sale -- may move it, and only with a reason.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="reserve reason", max_len=300)
    require_int_range(reserve_cents, what="reserve", low=0, high=MAX_MONEY_CENTS)
    on = on or date.today()
    with store.write():
        lot = get_lot(store, lot_ref)
        sale = get_sale(store, int(lot["sale_id"]))
        if lot["status"] not in ("consigned", "catalogued") or sale["status"] not in (
            "draft",
            "catalogued",
        ):
            raise ConflictError(
                f"lot {lot['code']} is {lot['status']} in a"
                f" {sale['status']} sale; its reserve can no longer move"
            )
        if reserve_cents > int(lot["estimate_high_cents"]):
            raise ValidationError("reserve is above the estimate high")
        if reserve_cents == int(lot["reserve_cents"]):
            raise ConflictError(
                f"lot {lot['code']} reserve is already"
                f" {format_money(reserve_cents)}"
            )
        if sale["status"] == "catalogued" and actor == sale["catalogued_by"]:
            raise ConflictError(
                "the reserve of a catalogued lot cannot be moved by"
                f" {actor}, who catalogued sale {sale['code']};"
                " a different actor must do it"
            )
        store.execute(
            "UPDATE auctions_lots SET reserve_cents = ? WHERE id = ?",
            (reserve_cents, lot["id"]),
        )
        store.audit(
            actor,
            "auction.lot.reserve",
            "auctions_lots",
            int(lot["id"]),
            {
                "code": lot["code"],
                "from_cents": int(lot["reserve_cents"]),
                "to_cents": reserve_cents,
                "reason": reason,
            },
        )
        return _lot_view(store, get_lot(store, int(lot["id"])), on)


def withdraw_lot(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Withdraw a lot before its sale opens; the number is kept."""
    actor = require_actor(actor)
    reason = require_text(reason, what="withdrawal reason", max_len=300)
    on = on or date.today()
    with store.write():
        lot = get_lot(store, lot_ref)
        sale = get_sale(store, int(lot["sale_id"]))
        check_transition("auction lot", str(lot["status"]), "withdrawn", LOT_STATUSES)
        if sale["status"] not in ("draft", "catalogued"):
            raise ConflictError(
                f"sale {sale['code']} is {sale['status']}; lots can"
                " only be withdrawn before the sale opens"
            )
        store.execute(
            "UPDATE auctions_lots SET status = 'withdrawn',"
            " withdrawn_on = ?, withdrawn_reason = ? WHERE id = ?",
            (on.isoformat(), reason, lot["id"]),
        )
        store.audit(
            actor,
            "auction.lot.withdraw",
            "auctions_lots",
            int(lot["id"]),
            {"code": lot["code"], "reason": reason},
        )
        return _lot_view(store, get_lot(store, int(lot["id"])), on)


def list_lots(
    store: Store,
    *,
    sale_ref: Ref | None = None,
    status: str | None = None,
    category: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(LOT_STATUSES), "lot status")
    if category is not None:
        require_choice(category, CATEGORIES, "lot category")
    on = on or date.today()
    sale_id = int(get_sale(store, sale_ref)["id"]) if sale_ref is not None else None
    rows = store.all(
        "SELECT l.* FROM auctions_lots l"
        " JOIN auctions_sales s ON s.id = l.sale_id"
        " ORDER BY s.sale_on, l.sale_id, l.lot_number, l.id"
    )
    return [
        _lot_view(store, row, on)
        for row in rows
        if (sale_id is None or int(row["sale_id"]) == sale_id)
        and (status is None or row["status"] == status)
        and (category is None or row["category"] == category)
    ]


def show_lot(store: Store, lot_ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _lot_view(store, get_lot(store, lot_ref), on, detail=True)


def register_bidder(
    store: Store,
    actor: str | None,
    sale_ref: Ref,
    *,
    name: str,
    paddle_number: int | None = None,
    customer_ref: Ref | None = None,
    email: str = "",
    phone: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Register a bidder for a sale and issue a paddle number."""
    actor = require_actor(actor)
    name = require_text(name, what="bidder name", max_len=160)
    email = email.strip()
    if email and ("@" not in email or " " in email):
        raise ValidationError(f"invalid bidder email: {email!r}")
    if len(phone.strip()) > 40:
        raise ValidationError("bidder phone is longer than 40 characters")
    if paddle_number is not None:
        require_int_range(paddle_number, what="paddle number", low=1, high=9999)
    on = on or date.today()
    with store.write():
        sale = get_sale(store, sale_ref)
        if sale["status"] not in ("draft", "catalogued", "open"):
            raise ConflictError(
                f"sale {sale['code']} is {sale['status']}; bidders"
                " register before or during the sale"
            )
        customer_id = _resolve_customer(store, customer_ref, what="a bidder")
        existing = store.all(
            "SELECT * FROM auctions_bidders WHERE sale_id = ?",
            (sale["id"],),
        )
        if customer_id is not None and any(
            row["customer_id"] is not None and int(row["customer_id"]) == customer_id
            for row in existing
        ):
            raise ConflictError(
                f"that customer already holds a paddle in sale" f" {sale['code']}"
            )
        if paddle_number is None:
            paddle_number = (
                max(
                    (int(row["paddle_number"]) for row in existing),
                    default=0,
                )
                + 1
            )
        elif any(int(row["paddle_number"]) == paddle_number for row in existing):
            raise ConflictError(
                f"paddle {paddle_number} is already issued in sale" f" {sale['code']}"
            )
        code = next_code(store, "auctions_bidders", "BDR")
        bidder_id = store.execute(
            "INSERT INTO auctions_bidders (code, sale_id,"
            " paddle_number, name, customer_id, email, phone, status,"
            " registered_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'registered', ?, ?, ?)",
            (
                code,
                sale["id"],
                paddle_number,
                name,
                customer_id,
                email,
                phone.strip(),
                on.isoformat(),
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "auction.bidder.register",
            "auctions_bidders",
            bidder_id,
            {
                "code": code,
                "sale": sale["code"],
                "paddle_number": paddle_number,
            },
        )
        return _bidder_view(store, get_bidder(store, bidder_id), on)


def set_bidder_status(
    store: Store,
    actor: str | None,
    bidder_ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Suspend or reinstate a bidder.

    A bidder who is currently leading on an unhammered lot cannot
    be suspended out from under the sale.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="status reason", max_len=300)
    on = on or date.today()
    with store.write():
        bidder = get_bidder(store, bidder_ref)
        check_transition("bidder", str(bidder["status"]), status, BIDDER_STATUSES)
        if status == "suspended":
            for lot in _sale_lots(store, int(bidder["sale_id"])):
                if lot["status"] != "catalogued":
                    continue
                top = _top_bid(store, int(lot["id"]))
                if top is not None and int(top["bidder_id"]) == int(bidder["id"]):
                    raise ConflictError(
                        f"bidder {bidder['code']} is leading on lot"
                        f" {lot['lot_number']} ({lot['code']});"
                        " hammer that lot before suspending them"
                    )
        store.execute(
            "UPDATE auctions_bidders SET status = ? WHERE id = ?",
            (status, bidder["id"]),
        )
        store.audit(
            actor,
            "auction.bidder.status",
            "auctions_bidders",
            int(bidder["id"]),
            {"code": bidder["code"], "status": status, "reason": reason},
        )
        return _bidder_view(store, get_bidder(store, int(bidder["id"])), on)


def list_bidders(
    store: Store,
    *,
    sale_ref: Ref | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(BIDDER_STATUSES), "bidder status")
    on = on or date.today()
    sale_id = int(get_sale(store, sale_ref)["id"]) if sale_ref is not None else None
    rows = store.all(
        "SELECT * FROM auctions_bidders" " ORDER BY sale_id, paddle_number, id"
    )
    return [
        _bidder_view(store, row, on)
        for row in rows
        if (sale_id is None or int(row["sale_id"]) == sale_id)
        and (status is None or row["status"] == status)
    ]


def show_bidder(
    store: Store, bidder_ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    return _bidder_view(store, get_bidder(store, bidder_ref), on, detail=True)


def _record_bid(
    store: Store,
    actor: str,
    lot: dict[str, Any],
    bidder: dict[str, Any],
    *,
    kind: str,
    amount_cents: int,
    max_cents: int,
    on: date,
) -> str:
    code = next_code(store, "auctions_bids", "BID")
    bid_id = store.execute(
        "INSERT INTO auctions_bids (code, lot_id, bidder_id, kind,"
        " amount_cents, max_cents, placed_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            lot["id"],
            bidder["id"],
            kind,
            amount_cents,
            max_cents,
            on.isoformat(),
            now_iso(),
        ),
    )
    store.audit(
        actor,
        f"auction.bid.{kind}",
        "auctions_bids",
        bid_id,
        {
            "code": code,
            "lot": lot["code"],
            "bidder": bidder["code"],
            "amount_cents": amount_cents,
        },
    )
    return code


def place_bid(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    bidder_ref: Ref,
    amount_cents: int | None = None,
    max_cents: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Bid on a catalogued lot in an open sale, proxy rules included.

    ``amount_cents`` is a floor bid, ``max_cents`` an absentee
    ceiling; give either or both (the ceiling may not sit below
    the floor bid).  A floor bid alone is its own ceiling.  The
    standing ceiling auto-raises against a challenger up to its
    maximum, a challenger who beats a ceiling leads one increment
    over it, and ties stay with the earlier ceiling.  The leading
    bidder may only raise their ceiling, never bid against
    themselves.
    """
    actor = require_actor(actor)
    if amount_cents is None and max_cents is None:
        raise ValidationError("a bid needs an amount, a maximum, or both")
    for value, what in (
        (amount_cents, "bid amount"),
        (max_cents, "bid maximum"),
    ):
        if value is not None:
            require_int_range(value, what=what, low=1, high=MAX_MONEY_CENTS)
    if amount_cents is not None and max_cents is not None and max_cents < amount_cents:
        raise ValidationError("bid maximum is below the bid amount")
    # One of the two was given, so the ceiling is always set.
    ceiling = max_cents if max_cents is not None else amount_cents or 0
    on = on or date.today()
    with store.write():
        lot = get_lot(store, lot_ref)
        sale = get_sale(store, int(lot["sale_id"]))
        bidder = get_bidder(store, bidder_ref)
        if int(bidder["sale_id"]) != int(sale["id"]):
            raise ConflictError(
                f"bidder {bidder['code']} is registered for another"
                f" sale, not {sale['code']}"
            )
        if sale["status"] != "open":
            raise ConflictError(
                f"sale {sale['code']} is {sale['status']}; bidding"
                " happens only while a sale is open"
            )
        if lot["status"] != "catalogued":
            raise ConflictError(
                f"lot {lot['code']} is {lot['status']}; only a"
                " catalogued lot takes bids"
            )
        if bidder["status"] != "registered":
            raise ConflictError(
                f"bidder {bidder['code']} is {bidder['status']} and" " cannot bid"
            )
        if (
            lot["seller_customer_id"] is not None
            and bidder["customer_id"] is not None
            and int(lot["seller_customer_id"]) == int(bidder["customer_id"])
        ) or str(bidder["name"]).casefold() == str(lot["seller_name"]).casefold():
            raise ConflictError(
                f"{bidder['name']} consigned lot {lot['lot_number']};"
                " a seller may not bid on their own lot"
            )
        top = _top_bid(store, int(lot["id"]))
        proxy_raised = False
        if top is not None and int(top["bidder_id"]) == int(bidder["id"]):
            standing = int(top["amount_cents"])
            current_ceiling = _bidder_ceiling(store, int(lot["id"]), int(bidder["id"]))
            if amount_cents is not None and amount_cents > standing:
                raise ConflictError(
                    f"bidder {bidder['code']} already leads lot"
                    f" {lot['lot_number']} at {format_money(standing)};"
                    " raise the maximum instead of bidding against"
                    " themselves"
                )
            if ceiling <= current_ceiling:
                raise ConflictError(
                    f"bidder {bidder['code']} already leads lot"
                    f" {lot['lot_number']}; a new maximum must pass"
                    " their standing ceiling"
                )
            _record_bid(
                store,
                actor,
                lot,
                bidder,
                kind="absentee",
                amount_cents=standing,
                max_cents=ceiling,
                on=on,
            )
        else:
            required = _next_minimum_cents(store, lot)
            if amount_cents is not None and amount_cents < required:
                raise ConflictError(
                    f"bid of {format_money(amount_cents)} is below the"
                    f" minimum {format_money(required)} for lot"
                    f" {lot['lot_number']}"
                )
            if ceiling < required:
                raise ConflictError(
                    f"maximum of {format_money(ceiling)} is below the"
                    f" minimum {format_money(required)} for lot"
                    f" {lot['lot_number']}"
                )
            kind = "floor" if amount_cents is not None else "absentee"
            if top is None:
                standing_amount = amount_cents if amount_cents is not None else required
                _record_bid(
                    store,
                    actor,
                    lot,
                    bidder,
                    kind=kind,
                    amount_cents=standing_amount,
                    max_cents=ceiling,
                    on=on,
                )
            else:
                leader = get_bidder(store, int(top["bidder_id"]))
                leader_ceiling = _bidder_ceiling(
                    store, int(lot["id"]), int(leader["id"])
                )
                leader_standing = int(top["amount_cents"])
                if ceiling <= leader_ceiling:
                    # The challenger is spent against the standing
                    # ceiling, which auto-raises one increment over
                    # the challenger's ceiling, capped at its own
                    # maximum; an exact tie stays with the leader.
                    _record_bid(
                        store,
                        actor,
                        lot,
                        bidder,
                        kind=kind,
                        amount_cents=ceiling,
                        max_cents=ceiling,
                        on=on,
                    )
                    raised = min(
                        leader_ceiling,
                        ceiling + minimum_increment_cents(ceiling),
                    )
                    _record_bid(
                        store,
                        actor,
                        lot,
                        leader,
                        kind="proxy",
                        amount_cents=max(raised, leader_standing),
                        max_cents=leader_ceiling,
                        on=on,
                    )
                    proxy_raised = True
                else:
                    # The challenger beats the ceiling: the leader's
                    # maximum is exercised in full, then the
                    # challenger leads one increment over it (or at
                    # their own higher floor bid).
                    if leader_ceiling > leader_standing:
                        _record_bid(
                            store,
                            actor,
                            lot,
                            leader,
                            kind="proxy",
                            amount_cents=leader_ceiling,
                            max_cents=leader_ceiling,
                            on=on,
                        )
                        proxy_raised = True
                    if amount_cents is not None and (amount_cents > leader_ceiling):
                        standing_amount = amount_cents
                    else:
                        standing_amount = min(
                            ceiling,
                            max(
                                required,
                                leader_ceiling
                                + minimum_increment_cents(leader_ceiling),
                            ),
                        )
                    _record_bid(
                        store,
                        actor,
                        lot,
                        bidder,
                        kind=kind,
                        amount_cents=standing_amount,
                        max_cents=ceiling,
                        on=on,
                    )
        new_top = _top_bid(store, int(lot["id"]))
        if new_top is None:  # pragma: no cover - a bid was just recorded
            raise ConflictError(f"lot {lot['code']} has no standing bid")
        leader = get_bidder(store, int(new_top["bidder_id"]))
        standing = int(new_top["amount_cents"])
        return {
            "lot": lot["code"],
            "sale": sale["code"],
            "lot_number": lot["lot_number"],
            "bidder": bidder["code"],
            "paddle_number": bidder["paddle_number"],
            "ceiling_cents": ceiling,
            "leading": int(leader["id"]) == int(bidder["id"]),
            "leading_bidder": leader["code"],
            "leading_paddle": leader["paddle_number"],
            "standing_cents": standing,
            "standing": format_money(standing),
            "next_minimum_cents": standing + minimum_increment_cents(standing),
            "reserve_met": standing >= int(lot["reserve_cents"]),
            "proxy_raised": proxy_raised,
            "bid_count": len(_lot_bids(store, int(lot["id"]))),
        }


def list_bids(store: Store, *, lot_ref: Ref | None = None) -> list[dict[str, Any]]:
    lot_id = int(get_lot(store, lot_ref)["id"]) if lot_ref is not None else None
    rows = store.all("SELECT * FROM auctions_bids ORDER BY id")
    return [
        _bid_view(store, row)
        for row in rows
        if lot_id is None or int(row["lot_id"]) == lot_id
    ]


def hammer_lot(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Close a lot: sold at the top bid if it meets the reserve."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        lot = get_lot(store, lot_ref)
        sale = get_sale(store, int(lot["sale_id"]))
        if sale["status"] != "open":
            raise ConflictError(
                f"sale {sale['code']} is {sale['status']}; lots are"
                " hammered only while a sale is open"
            )
        if lot["status"] != "catalogued":
            raise ConflictError(
                f"lot {lot['code']} is {lot['status']}; only a"
                " catalogued lot can be hammered"
            )
        top = _top_bid(store, int(lot["id"]))
        if top is not None and int(top["amount_cents"]) >= int(lot["reserve_cents"]):
            split = split_hammer(
                int(top["amount_cents"]),
                buyer_premium_percent=int(sale["buyer_premium_percent"]),
                seller_commission_percent=int(sale["seller_commission_percent"]),
                lot_fee_cents=int(sale["lot_fee_cents"]),
            )
            store.execute(
                "UPDATE auctions_lots SET status = 'sold',"
                " hammer_cents = ?, buyer_bidder_id = ?,"
                " premium_cents = ?, commission_cents = ?,"
                " fee_cents = ?, buyer_total_cents = ?,"
                " seller_proceeds_cents = ?, hammered_on = ?"
                " WHERE id = ?",
                (
                    split["hammer_cents"],
                    top["bidder_id"],
                    split["premium_cents"],
                    split["commission_cents"],
                    split["fee_cents"],
                    split["buyer_total_cents"],
                    split["seller_proceeds_cents"],
                    on.isoformat(),
                    lot["id"],
                ),
            )
            outcome = "sold"
        else:
            store.execute(
                "UPDATE auctions_lots SET status = 'unsold',"
                " hammered_on = ? WHERE id = ?",
                (on.isoformat(), lot["id"]),
            )
            outcome = "unsold"
        store.audit(
            actor,
            f"auction.lot.{outcome}",
            "auctions_lots",
            int(lot["id"]),
            {
                "code": lot["code"],
                "sale": sale["code"],
                "top_bid_cents": (
                    int(top["amount_cents"]) if top is not None else None
                ),
                "reserve_cents": int(lot["reserve_cents"]),
            },
        )
        return _lot_view(store, get_lot(store, int(lot["id"])), on)


def record_payment(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    amount_cents: int,
    method: str = "bank_transfer",
    reference: str = "",
    paid_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Take a buyer's payment, in part or in full, never over."""
    actor = require_actor(actor)
    require_choice(method, PAYMENT_METHODS, "payment method")
    require_int_range(amount_cents, what="payment amount", low=1, high=MAX_MONEY_CENTS)
    on = on or date.today()
    paid_on = paid_on or on
    if paid_on > on:
        raise ValidationError("a payment cannot be dated in the future")
    with store.write():
        lot = get_lot(store, lot_ref)
        if lot["status"] != "sold":
            raise ConflictError(
                f"lot {lot['code']} is {lot['status']}; only a sold"
                " lot takes a buyer's payment"
            )
        if lot["hammered_on"] and paid_on < _parse_stored(lot["hammered_on"]):
            raise ValidationError("a payment cannot predate the hammer falling")
        balance = int(lot["buyer_total_cents"] or 0) - _lot_paid_cents(
            store, int(lot["id"])
        )
        if amount_cents > balance:
            raise ConflictError(
                f"payment of {format_money(amount_cents)} overpays"
                f" lot {lot['lot_number']} ({format_money(balance)}"
                " owing)"
            )
        code = next_code(store, "auctions_payments", "APAY")
        payment_id = store.execute(
            "INSERT INTO auctions_payments (code, lot_id,"
            " amount_cents, paid_on, method, reference, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                lot["id"],
                amount_cents,
                paid_on.isoformat(),
                method,
                reference.strip()[:120],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "auction.payment.record",
            "auctions_payments",
            payment_id,
            {
                "code": code,
                "lot": lot["code"],
                "amount_cents": amount_cents,
            },
        )
        view = _lot_view(store, get_lot(store, int(lot["id"])), on)
        view["payment"] = code
        return view


def list_payments(
    store: Store,
    *,
    lot_ref: Ref | None = None,
    sale_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    lot_id = int(get_lot(store, lot_ref)["id"]) if lot_ref is not None else None
    sale_id = int(get_sale(store, sale_ref)["id"]) if sale_ref is not None else None
    rows = store.all(
        "SELECT p.* FROM auctions_payments p"
        " JOIN auctions_lots l ON l.id = p.lot_id"
        " ORDER BY p.paid_on, p.id"
    )
    views = []
    for row in rows:
        if lot_id is not None and int(row["lot_id"]) != lot_id:
            continue
        if sale_id is not None:
            lot = get_lot(store, int(row["lot_id"]))
            if int(lot["sale_id"]) != sale_id:
                continue
        views.append(_payment_view(store, row))
    return views


def collect_lot(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    collected_by: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Hand a sold lot to its buyer, once paid in full."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        lot = get_lot(store, lot_ref)
        if lot["status"] != "sold":
            raise ConflictError(
                f"lot {lot['code']} is {lot['status']}; only a sold" " lot is collected"
            )
        if lot["collected_on"]:
            raise ConflictError(
                f"lot {lot['code']} was already collected on" f" {lot['collected_on']}"
            )
        balance = int(lot["buyer_total_cents"] or 0) - _lot_paid_cents(
            store, int(lot["id"])
        )
        if balance > 0:
            raise ConflictError(
                f"lot {lot['lot_number']} still owes"
                f" {format_money(balance)}; collection waits for"
                " payment in full"
            )
        if lot["hammered_on"] and on < _parse_stored(lot["hammered_on"]):
            raise ValidationError("a lot cannot be collected before the sale")
        buyer = get_bidder(store, int(lot["buyer_bidder_id"]))
        collector = collected_by.strip()[:160] or str(buyer["name"])
        store.execute(
            "UPDATE auctions_lots SET collected_on = ?,"
            " collected_by = ? WHERE id = ?",
            (on.isoformat(), collector, lot["id"]),
        )
        store.audit(
            actor,
            "auction.lot.collect",
            "auctions_lots",
            int(lot["id"]),
            {"code": lot["code"], "collected_by": collector},
        )
        return _lot_view(store, get_lot(store, int(lot["id"])), on)


def return_lot(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    returned_to: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Return an unsold or withdrawn lot to its seller."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        lot = get_lot(store, lot_ref)
        if lot["status"] not in ("unsold", "withdrawn"):
            raise ConflictError(
                f"lot {lot['code']} is {lot['status']}; only an"
                " unsold or withdrawn lot goes back to its seller"
            )
        if lot["returned_on"]:
            raise ConflictError(
                f"lot {lot['code']} was already returned on" f" {lot['returned_on']}"
            )
        recipient = returned_to.strip()[:160] or str(lot["seller_name"])
        store.execute(
            "UPDATE auctions_lots SET returned_on = ?," " returned_to = ? WHERE id = ?",
            (on.isoformat(), recipient, lot["id"]),
        )
        store.audit(
            actor,
            "auction.lot.return",
            "auctions_lots",
            int(lot["id"]),
            {"code": lot["code"], "returned_to": recipient},
        )
        return _lot_view(store, get_lot(store, int(lot["id"])), on)


def record_payout(
    store: Store,
    actor: str | None,
    lot_ref: Ref,
    *,
    method: str = "bank_transfer",
    reference: str = "",
    paid_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Pay a seller their frozen proceeds.

    Only once the buyer has paid in full and the sale has closed,
    and never by whoever closed the sale: money out needs a
    second person.  The amount is the frozen proceeds, never
    asserted by the caller.
    """
    actor = require_actor(actor)
    require_choice(method, PAYMENT_METHODS, "payout method")
    on = on or date.today()
    paid_on = paid_on or on
    if paid_on > on:
        raise ValidationError("a payout cannot be dated in the future")
    with store.write():
        lot = get_lot(store, lot_ref)
        sale = get_sale(store, int(lot["sale_id"]))
        if lot["status"] != "sold":
            raise ConflictError(
                f"lot {lot['code']} is {lot['status']}; only a sold"
                " lot pays its seller"
            )
        if sale["status"] not in ("closed", "settled"):
            raise ConflictError(
                f"sale {sale['code']} is {sale['status']}; seller"
                " payouts wait until the sale has closed"
            )
        if _payout_row(store, int(lot["id"])) is not None:
            raise ConflictError(f"lot {lot['code']} seller has already been paid out")
        balance = int(lot["buyer_total_cents"] or 0) - _lot_paid_cents(
            store, int(lot["id"])
        )
        if balance > 0:
            raise ConflictError(
                f"lot {lot['lot_number']} buyer still owes"
                f" {format_money(balance)}; the seller is paid only"
                " after the buyer"
            )
        if actor == sale["closed_by"]:
            raise ConflictError(
                f"{actor} closed sale {sale['code']}; a different"
                " actor must record seller payouts"
            )
        if sale["closed_on"] and paid_on < _parse_stored(sale["closed_on"]):
            raise ValidationError("a payout cannot predate the sale closing")
        amount = int(lot["seller_proceeds_cents"] or 0)
        code = next_code(store, "auctions_payouts", "APOU")
        payout_id = store.execute(
            "INSERT INTO auctions_payouts (code, lot_id,"
            " amount_cents, paid_on, method, reference, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                lot["id"],
                amount,
                paid_on.isoformat(),
                method,
                reference.strip()[:120],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "auction.payout.record",
            "auctions_payouts",
            payout_id,
            {"code": code, "lot": lot["code"], "amount_cents": amount},
        )
        view = _lot_view(store, get_lot(store, int(lot["id"])), on)
        view["payout_code"] = code
        return view


def list_payouts(
    store: Store,
    *,
    lot_ref: Ref | None = None,
    sale_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    lot_id = int(get_lot(store, lot_ref)["id"]) if lot_ref is not None else None
    sale_id = int(get_sale(store, sale_ref)["id"]) if sale_ref is not None else None
    rows = store.all(
        "SELECT p.* FROM auctions_payouts p"
        " JOIN auctions_lots l ON l.id = p.lot_id"
        " ORDER BY p.paid_on, p.id"
    )
    views = []
    for row in rows:
        if lot_id is not None and int(row["lot_id"]) != lot_id:
            continue
        if sale_id is not None:
            lot = get_lot(store, int(row["lot_id"]))
            if int(lot["sale_id"]) != sale_id:
                continue
        views.append(_payout_view(store, row))
    return views


def _unpaid_buyers(
    store: Store, lots: list[dict[str, Any]], on: date
) -> list[dict[str, Any]]:
    """Outstanding buyer balances aggregated by paddle."""
    by_bidder: dict[int, dict[str, Any]] = {}
    for lot in lots:
        if lot["status"] != "sold":
            continue
        balance = int(lot["buyer_total_cents"] or 0) - _lot_paid_cents(
            store, int(lot["id"])
        )
        if balance <= 0:
            continue
        sale = get_sale(store, int(lot["sale_id"]))
        due = _due_on(sale, "payment_due_days")
        buyer = get_bidder(store, int(lot["buyer_bidder_id"]))
        entry = by_bidder.setdefault(
            int(buyer["id"]),
            {
                "bidder": buyer["code"],
                "paddle_number": buyer["paddle_number"],
                "buyer_name": buyer["name"],
                "sale": sale["code"],
                "lots": [],
                "balance_cents": 0,
                "overdue": False,
            },
        )
        entry["lots"].append(str(lot["code"]))
        entry["balance_cents"] = int(entry["balance_cents"]) + balance
        if due is not None and due < on:
            entry["overdue"] = True
    return sorted(by_bidder.values(), key=lambda item: -int(item["balance_cents"]))


def _top_lots(lots: list[dict[str, Any]], limit: int = 5) -> list[dict[str, Any]]:
    sold = [lot for lot in lots if lot["status"] == "sold"]
    sold.sort(key=lambda lot: -int(lot["hammer_cents"] or 0))
    return [
        {
            "lot": lot["code"],
            "lot_number": lot["lot_number"],
            "title": lot["title"],
            "category": lot["category"],
            "hammer_cents": int(lot["hammer_cents"] or 0),
            "hammer": format_money(int(lot["hammer_cents"] or 0)),
        }
        for lot in sold[:limit]
    ]


def due_list(
    store: Store, *, on: date | None = None, within_days: int = 30
) -> dict[str, Any]:
    """Overdue money and lots, payouts ready, sales due to open."""
    on = on or date.today()
    within_days = require_int_range(within_days, what="within_days", low=0, high=3650)
    horizon = on + timedelta(days=within_days)
    unpaid_overdue: list[dict[str, Any]] = []
    collections_overdue: list[dict[str, Any]] = []
    returns_overdue: list[dict[str, Any]] = []
    payouts_ready: list[dict[str, Any]] = []
    for sale in store.all("SELECT * FROM auctions_sales ORDER BY sale_on, id"):
        payment_due = _due_on(sale, "payment_due_days")
        collection_due = _due_on(sale, "collection_due_days")
        return_due = _due_on(sale, "return_due_days")
        for lot in _sale_lots(store, int(sale["id"])):
            if lot["status"] == "sold":
                balance = int(lot["buyer_total_cents"] or 0) - _lot_paid_cents(
                    store, int(lot["id"])
                )
                buyer = get_bidder(store, int(lot["buyer_bidder_id"]))
                if balance > 0 and payment_due is not None and payment_due < on:
                    unpaid_overdue.append(
                        {
                            "lot": lot["code"],
                            "sale": sale["code"],
                            "lot_number": lot["lot_number"],
                            "buyer": buyer["code"],
                            "buyer_name": buyer["name"],
                            "balance_cents": balance,
                            "payment_due_on": payment_due.isoformat(),
                            "days_overdue": (on - payment_due).days,
                        }
                    )
                if (
                    balance <= 0
                    and not lot["collected_on"]
                    and collection_due is not None
                    and collection_due < on
                ):
                    collections_overdue.append(
                        {
                            "lot": lot["code"],
                            "sale": sale["code"],
                            "lot_number": lot["lot_number"],
                            "buyer_name": buyer["name"],
                            "collection_due_on": (collection_due.isoformat()),
                            "days_overdue": (on - collection_due).days,
                        }
                    )
                if (
                    balance <= 0
                    and sale["status"] in ("closed", "settled")
                    and _payout_row(store, int(lot["id"])) is None
                ):
                    payouts_ready.append(
                        {
                            "lot": lot["code"],
                            "sale": sale["code"],
                            "lot_number": lot["lot_number"],
                            "seller_name": lot["seller_name"],
                            "proceeds_cents": int(lot["seller_proceeds_cents"] or 0),
                            "closed_by": sale["closed_by"],
                        }
                    )
            if (
                lot["status"] in ("unsold", "withdrawn")
                and not lot["returned_on"]
                and return_due is not None
                and return_due < on
            ):
                returns_overdue.append(
                    {
                        "lot": lot["code"],
                        "sale": sale["code"],
                        "lot_number": lot["lot_number"],
                        "seller_name": lot["seller_name"],
                        "status": lot["status"],
                        "return_due_on": return_due.isoformat(),
                        "days_overdue": (on - return_due).days,
                    }
                )
    sales_due_to_open = [
        {
            "sale": sale["code"],
            "title": sale["title"],
            "sale_on": sale["sale_on"],
            "venue": sale["venue"],
            "days_until": (_parse_stored(sale["sale_on"]) - on).days,
        }
        for sale in store.all(
            "SELECT * FROM auctions_sales WHERE status = 'catalogued'"
            " ORDER BY sale_on, id"
        )
        if _parse_stored(sale["sale_on"]) <= horizon
    ]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "unpaid_overdue": unpaid_overdue,
        "collections_overdue": collections_overdue,
        "returns_overdue": returns_overdue,
        "payouts_ready": payouts_ready,
        "sales_due_to_open": sales_due_to_open,
        "count": (
            len(unpaid_overdue)
            + len(collections_overdue)
            + len(returns_overdue)
            + len(payouts_ready)
            + len(sales_due_to_open)
        ),
    }


def _sale_report(store: Store, sale: dict[str, Any], on: date) -> dict[str, Any]:
    lots = _sale_lots(store, int(sale["id"]))
    view = _sale_view(store, sale, on)
    by_category: dict[str, dict[str, int]] = {}
    for lot in lots:
        if lot["status"] in ("consigned", "withdrawn"):
            continue
        entry = by_category.setdefault(
            str(lot["category"]),
            {"offered": 0, "sold": 0, "hammer_cents": 0},
        )
        entry["offered"] += 1
        if lot["status"] == "sold":
            entry["sold"] += 1
            entry["hammer_cents"] += int(lot["hammer_cents"] or 0)
    by_seller: dict[str, dict[str, Any]] = {}
    for lot in lots:
        if lot["status"] != "sold":
            continue
        entry = by_seller.setdefault(
            str(lot["seller_name"]),
            {
                "seller_name": lot["seller_name"],
                "lots_sold": 0,
                "hammer_cents": 0,
                "proceeds_cents": 0,
                "paid_out_cents": 0,
            },
        )
        entry["lots_sold"] = int(entry["lots_sold"]) + 1
        entry["hammer_cents"] = int(entry["hammer_cents"]) + int(
            lot["hammer_cents"] or 0
        )
        entry["proceeds_cents"] = int(entry["proceeds_cents"]) + int(
            lot["seller_proceeds_cents"] or 0
        )
        payout = _payout_row(store, int(lot["id"]))
        if payout is not None:
            entry["paid_out_cents"] = int(entry["paid_out_cents"]) + int(
                payout["amount_cents"]
            )
    return {
        "on": on.isoformat(),
        "sale": view["code"],
        "title": view["title"],
        "status": view["status"],
        "sale_on": view["sale_on"],
        "lots": view["lots"],
        "lots_by_status": view["lots_by_status"],
        "bidders": view["bidders"],
        "sell_through_percent": view["sell_through_percent"],
        "estimate_low_cents": view["estimate_low_cents"],
        "estimate_high_cents": view["estimate_high_cents"],
        "hammer_cents": view["hammer_cents"],
        "hammer": view["hammer"],
        "premium_cents": view["premium_cents"],
        "commission_cents": view["commission_cents"],
        "fee_cents": view["fee_cents"],
        "railway_income_cents": int(view["premium_cents"])
        + int(view["commission_cents"])
        + int(view["fee_cents"]),
        "buyer_total_cents": view["buyer_total_cents"],
        "paid_cents": view["paid_cents"],
        "outstanding_cents": view["outstanding_cents"],
        "proceeds_cents": view["proceeds_cents"],
        "paid_out_cents": view["paid_out_cents"],
        "payout_outstanding_cents": view["payout_outstanding_cents"],
        "top_lots": _top_lots(lots),
        "unpaid_buyers": _unpaid_buyers(store, lots, on),
        "awaiting_collection": [
            {
                "lot": lot["code"],
                "lot_number": lot["lot_number"],
                "title": lot["title"],
            }
            for lot in lots
            if lot["status"] == "sold"
            and not lot["collected_on"]
            and int(lot["buyer_total_cents"] or 0)
            - _lot_paid_cents(store, int(lot["id"]))
            <= 0
        ],
        "awaiting_return": [
            {
                "lot": lot["code"],
                "lot_number": lot["lot_number"],
                "title": lot["title"],
                "seller_name": lot["seller_name"],
                "status": lot["status"],
            }
            for lot in lots
            if lot["status"] in ("unsold", "withdrawn") and not lot["returned_on"]
        ],
        "by_category": by_category,
        "by_seller": sorted(
            by_seller.values(), key=lambda item: str(item["seller_name"])
        ),
    }


def report(
    store: Store,
    *,
    sale_ref: Ref | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Settlement summary for one sale, or the whole auction book."""
    on = on or date.today()
    if sale_ref is not None:
        return _sale_report(store, get_sale(store, sale_ref), on)
    sales = store.all("SELECT * FROM auctions_sales ORDER BY sale_on, id")
    by_status: dict[str, int] = {}
    for sale in sales:
        status = str(sale["status"])
        by_status[status] = by_status.get(status, 0) + 1
    lots = store.all("SELECT * FROM auctions_lots ORDER BY id")
    lots_by_status: dict[str, int] = {}
    for lot in lots:
        status = str(lot["status"])
        lots_by_status[status] = lots_by_status.get(status, 0) + 1
    money = [_sale_money(store, sale) for sale in sales]
    totals = {
        key: sum(item[key] for item in money)
        for key in (
            "hammer_cents",
            "premium_cents",
            "commission_cents",
            "fee_cents",
            "buyer_total_cents",
            "paid_cents",
            "outstanding_cents",
            "proceeds_cents",
            "paid_out_cents",
            "payout_outstanding_cents",
        )
    }
    return {
        "on": on.isoformat(),
        "sales": len(sales),
        "sales_by_status": by_status,
        "lots": len(lots),
        "lots_by_status": lots_by_status,
        "sell_through_percent": _sell_through_percent(
            lots_by_status.get("sold", 0), lots_by_status.get("unsold", 0)
        ),
        "hammer_cents": totals["hammer_cents"],
        "hammer": format_money(totals["hammer_cents"]),
        "premium_cents": totals["premium_cents"],
        "commission_cents": totals["commission_cents"],
        "fee_cents": totals["fee_cents"],
        "railway_income_cents": totals["premium_cents"]
        + totals["commission_cents"]
        + totals["fee_cents"],
        "buyer_total_cents": totals["buyer_total_cents"],
        "paid_cents": totals["paid_cents"],
        "outstanding_cents": totals["outstanding_cents"],
        "proceeds_cents": totals["proceeds_cents"],
        "paid_out_cents": totals["paid_out_cents"],
        "payout_outstanding_cents": totals["payout_outstanding_cents"],
        "top_lots": _top_lots(lots),
        "unpaid_buyers": _unpaid_buyers(store, lots, on),
        "sales_summary": [
            {
                "sale": sale["code"],
                "title": sale["title"],
                "sale_on": sale["sale_on"],
                "status": sale["status"],
                "hammer_cents": item["hammer_cents"],
                "outstanding_cents": item["outstanding_cents"],
            }
            for sale, item in zip(sales, money, strict=True)
        ],
    }
