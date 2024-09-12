"""Asset sponsorship and naming: sponsors, agreements and benefits.

Companies, individuals and trusts sponsor a named piece of the
railway -- a locomotive, a carriage, a station, a bridge, a signal
box -- for a term of whole years.  A sponsorable asset is registered
once, optionally linked to the real locomotive / vehicle / station /
structure / signal-asset row it stands for (validated against that
table, snapshotting its name), and carries an exclusivity tier:
``exclusive`` assets take a single sponsor at a time and may carry
naming rights, ``shared`` assets take up to four concurrent sponsors
and never naming rights.  The annual fee is never asserted: it comes
from the rate card by asset kind and tier and is frozen on the
agreement at signing, so a later rate-card change cannot rewrite a
live deal.  Availability is derived from the agreements that occupy
the asset, never stored.

An agreement runs ``draft -> active -> expired / terminated /
renewed`` (a draft may instead be cancelled).  Occupancy is reserved
from drafting, so two drafts cannot race for the same exclusive
asset: overlapping occupying agreements (draft, active, renewed, or
expired-by-date) are refused on an exclusive asset, the concurrency
sweep on a shared asset must stay within the cap at every point of
the term, and one sponsor may not hold two overlapping agreements on
the same asset.  Terms are whole years -- three to ten exclusive,
one to five shared -- ending the day before the anniversary, so a
successor starting the next day touches but never overlaps.

Money runs on its own ledger, not the invoice system.  Signing
generates the instalment schedule (annual or quarterly, splitting
the contract total to the cent, remainder on the earliest
instalments); payments land against instalments and may not overpay
one.  An agreement cannot activate until its first instalment is
paid in full.  Overdue is derived from due dates; termination for
non-payment is only allowed once an instalment is more than the
grace period overdue, and any other early termination freezes a fee
of a quarter of the pro-rata remaining contract value.  Instalments
falling due after a termination are void; earlier ones stay owed.

Benefits are derived from the frozen annual fee band: footplate
rides, gala tickets, cab visits and workshop tours carry an annual
allowance per agreement year (anniversary-based), usage consumes it,
overuse is refused, and unused allowance does not roll over.  A
plaque text is proposed, approved or rejected by a different actor,
and installed only while the agreement is live inside its term;
installing a replacement supersedes the old plaque, and a naming
agreement's plaque must carry the display name.  Renewal is allowed
inside a window around expiry and creates a successor agreement
starting the day after the old term ends, re-priced from the rate
card, with exclusivity rechecked; the predecessor becomes
``renewed`` but still occupies its own term.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from typing import Any

from .billing import get_customer
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .signalling import get_asset as get_signal_asset
from .stock import get_locomotive, get_vehicle
from .store import Store, lookup_code_or_id, next_code, now_iso
from .structures import get_structure
from .values import (
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int
ASSET_KINDS = (
    "locomotive",
    "vehicle",
    "station",
    "structure",
    "signal_box",
    "other",
)
TIERS = ("exclusive", "shared")
SPONSOR_KINDS = ("company", "individual", "trust")
BILLING_CYCLES = ("annual", "quarterly")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "other")
BENEFIT_KINDS = (
    "footplate_ride",
    "gala_ticket",
    "cab_visit",
    "workshop_tour",
)
TERMINATION_KINDS = ("non_payment", "sponsor_request", "mutual", "breach")
# Annual rate card in cents, by asset kind then tier.  Frozen onto
# each agreement at signing; this table only prices new deals.
RATE_CARD_CENTS: dict[str, dict[str, int]] = {
    "locomotive": {"exclusive": 500_000, "shared": 150_000},
    "station": {"exclusive": 400_000, "shared": 100_000},
    "vehicle": {"exclusive": 250_000, "shared": 75_000},
    "structure": {"exclusive": 200_000, "shared": 60_000},
    "signal_box": {"exclusive": 150_000, "shared": 50_000},
    "other": {"exclusive": 100_000, "shared": 30_000},
}
TERM_YEARS: dict[str, tuple[int, int]] = {
    "exclusive": (3, 10),
    "shared": (1, 5),
}
SHARED_CAP = 4
# Annual benefit allowance by frozen-fee band: (fee floor in cents,
# allowance per benefit kind).  Checked from the top band down.
BENEFIT_BANDS: tuple[tuple[int, dict[str, int]], ...] = (
    (
        400_000,
        {
            "footplate_ride": 4,
            "gala_ticket": 16,
            "cab_visit": 8,
            "workshop_tour": 10,
        },
    ),
    (
        150_000,
        {
            "footplate_ride": 2,
            "gala_ticket": 8,
            "cab_visit": 4,
            "workshop_tour": 6,
        },
    ),
    (
        50_000,
        {
            "footplate_ride": 1,
            "gala_ticket": 4,
            "cab_visit": 2,
            "workshop_tour": 4,
        },
    ),
    (
        0,
        {
            "footplate_ride": 0,
            "gala_ticket": 2,
            "cab_visit": 1,
            "workshop_tour": 2,
        },
    ),
)
NAME_ON_BOARD_FEE_CENTS = 100_000
ASSET_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
SPONSOR_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("inactive",),
    "inactive": ("active",),
}
AGREEMENT_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("active", "cancelled"),
    "active": ("expired", "terminated", "renewed"),
    "expired": ("renewed",),
    "terminated": (),
    "renewed": (),
    "cancelled": (),
}
PLAQUE_STATUSES: dict[str, tuple[str, ...]] = {
    "proposed": ("approved", "rejected"),
    "approved": ("installed",),
    "rejected": (),
    "installed": ("superseded",),
    "superseded": (),
}
# Statuses whose agreement still occupies its asset for its term.
# ``renewed`` counts: the predecessor's term is still running even
# though a successor exists.  Terminated agreements occupy only up
# to their termination date (handled in ``_occupancy_end``).
OCCUPYING_STATUSES = ("draft", "active", "renewed", "expired")
LIVE_STATUSES = ("active", "renewed")
GRACE_DAYS = 30
TERMINATION_FEE_PERCENT = 25
RENEWAL_EARLY_DAYS = 180
RENEWAL_LATE_DAYS = 90
EXPIRING_SOON_DAYS = 90
PLAQUE_MIN_CHARS = 3
PLAQUE_MAX_CHARS = 120
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Asset kind -> (foreign-key column, getter, snapshot-name builder).
# ``other`` assets stand alone; every mapped kind validates its
# optional reference against the real table.
_ASSET_FK_COLUMNS = {
    "locomotive": "locomotive_id",
    "vehicle": "vehicle_id",
    "station": "station_id",
    "structure": "structure_id",
    "signal_box": "signal_asset_id",
}


def annual_rate_cents(kind: str, tier: str) -> int:
    """The rate-card annual fee for an asset kind and tier."""
    require_choice(kind, ASSET_KINDS, "asset kind")
    require_choice(tier, TIERS, "tier")
    return RATE_CARD_CENTS[kind][tier]


def rate_card() -> dict[str, Any]:
    """The whole rate card, for display before signing anything."""
    return {
        "rates": [
            {
                "kind": kind,
                "exclusive_annual_cents": RATE_CARD_CENTS[kind]["exclusive"],
                "exclusive_annual": format_money(RATE_CARD_CENTS[kind]["exclusive"]),
                "shared_annual_cents": RATE_CARD_CENTS[kind]["shared"],
                "shared_annual": format_money(RATE_CARD_CENTS[kind]["shared"]),
            }
            for kind in ASSET_KINDS
        ],
        "shared_cap": SHARED_CAP,
        "term_years": {
            tier: {"min": low, "max": high} for tier, (low, high) in TERM_YEARS.items()
        },
    }


def benefit_allowance(annual_fee_cents: int) -> dict[str, int]:
    """Annual allowance per benefit kind for a frozen annual fee."""
    for floor, allowance in BENEFIT_BANDS:
        if annual_fee_cents >= floor:
            return dict(allowance)
    return dict(BENEFIT_BANDS[-1][1])


def add_years(day: date, years: int) -> date:
    """Anniversary date, clamping 29 February to 28 February."""
    try:
        return day.replace(year=day.year + years)
    except ValueError:
        return day.replace(year=day.year + years, day=28)


def add_months(day: date, months: int) -> date:
    """Same day ``months`` later, clamped to the month's last day."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def term_end(starts_on: date, years: int) -> date:
    """Last day of a whole-year term starting on ``starts_on``."""
    return add_years(starts_on, years) - timedelta(days=1)


def agreement_year_on(starts_on: date, used_on: date) -> int:
    """1-based agreement year containing ``used_on`` (anniversary based)."""
    year = used_on.year - starts_on.year
    if add_years(starts_on, year) > used_on:
        year -= 1
    return year + 1


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_asset(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "sponsorships_assets", ref, "sponsorable asset")


def get_sponsor(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "sponsorships_sponsors", ref, "sponsor")


def get_agreement(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "sponsorships_agreements", ref, "sponsorship agreement")


def get_instalment(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "sponsorships_instalments", ref, "instalment")


def get_plaque(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "sponsorships_plaques", ref, "plaque")


def _parse_stored(text: Any) -> date:
    return date.fromisoformat(str(text))


def _derived_status(row: dict[str, Any], on: date) -> str:
    """Stored status, with expiry derived from the term end."""
    status = str(row["status"])
    if status in LIVE_STATUSES and _parse_stored(row["ends_on"]) < on:
        return "expired"
    return status


def _occupancy_end(row: dict[str, Any]) -> date:
    """Last day an agreement keeps other sponsors off its asset."""
    if row["status"] == "terminated" and row["terminated_on"]:
        return _parse_stored(row["terminated_on"])
    return _parse_stored(row["ends_on"])


def _occupying(
    store: Store, asset_id: int, *, exclude_id: int | None = None
) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT * FROM sponsorships_agreements WHERE asset_id = ?"
        " AND status IN ('draft', 'active', 'renewed', 'expired',"
        " 'terminated') ORDER BY starts_on, id",
        (asset_id,),
    )
    return [row for row in rows if row["id"] != exclude_id]


def _overlaps(starts_on: date, ends_on: date, other: dict[str, Any]) -> bool:
    """Inclusive overlap; touching terms (end + 1 = start) are fine."""
    return (
        starts_on <= _occupancy_end(other)
        and _parse_stored(other["starts_on"]) <= ends_on
    )


def _check_exclusivity(
    store: Store,
    asset: dict[str, Any],
    sponsor_id: int,
    starts_on: date,
    ends_on: date,
    *,
    exclude_id: int | None = None,
) -> None:
    """Exclusivity, shared cap and one-deal-per-sponsor gates.

    Occupancy is reserved from drafting.  On a shared asset the cap
    is a concurrency sweep, not a plain overlap count: agreements
    overlapping the new term at different times do not stack.
    """
    overlapping = [
        row
        for row in _occupying(store, int(asset["id"]), exclude_id=exclude_id)
        if _overlaps(starts_on, ends_on, row)
    ]
    for row in overlapping:
        if int(row["sponsor_id"]) == sponsor_id:
            raise ConflictError(
                f"sponsor already holds agreement {row['code']} on"
                f" {asset['code']} overlapping {starts_on} to {ends_on}"
            )
    if asset["tier"] == "exclusive":
        if overlapping:
            other = overlapping[0]
            raise ConflictError(
                f"{asset['code']} is exclusive and already occupied by"
                f" agreement {other['code']} ({other['starts_on']} to"
                f" {_occupancy_end(other).isoformat()})"
            )
        return
    events: list[tuple[date, int]] = [(starts_on, 1), (ends_on + timedelta(1), -1)]
    for row in overlapping:
        begin = max(starts_on, _parse_stored(row["starts_on"]))
        finish = min(ends_on, _occupancy_end(row))
        events.append((begin, 1))
        events.append((finish + timedelta(days=1), -1))
    running = 0
    # Ends sort before starts on the same day: a term ending the day
    # before another begins never stacks with it.
    for _, delta in sorted(events, key=lambda e: (e[0], e[1])):
        running += delta
        if running > SHARED_CAP:
            raise ConflictError(
                f"{asset['code']} already has {SHARED_CAP} concurrent"
                f" shared sponsors inside {starts_on} to {ends_on}"
            )


def _resolve_asset_ref(store: Store, kind: str, ref: Ref) -> tuple[int, str, str]:
    """Validate a mapped asset reference; return (id, code, name)."""
    if kind == "locomotive":
        row = get_locomotive(store, ref)
        label = str(row["name"] or row["number"])
        return int(row["id"]), str(row["number"]), label
    if kind == "vehicle":
        row = get_vehicle(store, ref)
        return int(row["id"]), str(row["number"]), str(row["number"])
    if kind == "station":
        row = get_station(store, ref)
        return int(row["id"]), str(row["code"]), str(row["name"])
    if kind == "structure":
        row = get_structure(store, ref)
        return int(row["id"]), str(row["code"]), str(row["name"])
    row = get_signal_asset(store, ref)
    if row["kind"] != "signal_box":
        raise ValidationError(
            f"signalling asset {row['code']} is a {row['kind']}," " not a signal_box"
        )
    return int(row["id"]), str(row["code"]), str(row["name"])


def _asset_ref_code(store: Store, row: dict[str, Any]) -> str | None:
    """Code/number of the real row an asset stands for, if linked."""
    kind = str(row["kind"])
    column = _ASSET_FK_COLUMNS.get(kind)
    if column is None or row[column] is None:
        return None
    table = {
        "locomotive": ("locomotives", "number"),
        "vehicle": ("vehicles", "number"),
        "station": ("stations", "code"),
        "structure": ("structures", "code"),
        "signal_box": ("signal_assets", "code"),
    }[kind]
    found = store.one(
        f"SELECT {table[1]} AS ref FROM {table[0]} WHERE id = ?",  # noqa: S608
        (row[column],),
    )
    return str(found["ref"]) if found else None


def _asset_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    occupying = _occupying(store, int(row["id"]))
    current = [
        item
        for item in occupying
        if _parse_stored(item["starts_on"]) <= on <= _occupancy_end(item)
        and item["status"] in LIVE_STATUSES
    ]
    reserved = [
        item for item in occupying if _occupancy_end(item) >= on and item not in current
    ]
    if row["status"] == "retired":
        availability = "retired"
    elif current:
        availability = "sponsored"
    elif reserved:
        availability = "reserved"
    else:
        availability = "available"
    slots_used = len(
        [
            item
            for item in occupying
            if _parse_stored(item["starts_on"]) <= on <= _occupancy_end(item)
        ]
    )
    future_ends = [
        _occupancy_end(item) for item in occupying if _occupancy_end(item) >= on
    ]
    rate = annual_rate_cents(str(row["kind"]), str(row["tier"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "ref": _asset_ref_code(store, row),
        "name": row["name"],
        "tier": row["tier"],
        "status": row["status"],
        "availability": availability,
        "annual_rate_cents": rate,
        "annual_rate": format_money(rate),
        "shared_cap": SHARED_CAP if row["tier"] == "shared" else 1,
        "slots_used": slots_used,
        "slots_free": max(
            0, (SHARED_CAP if row["tier"] == "shared" else 1) - slots_used
        ),
        "current_agreements": [str(item["code"]) for item in current],
        "reserved_agreements": [str(item["code"]) for item in reserved],
        "next_available_on": (
            (max(future_ends) + timedelta(days=1)).isoformat()
            if future_ends and row["tier"] == "exclusive"
            else None
        ),
        "notes": row["notes"],
    }


def register_asset(
    store: Store,
    actor: str | None,
    *,
    code: str,
    kind: str,
    tier: str,
    ref: Ref | None = None,
    name: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Register a sponsorable asset, optionally linked to a real row."""
    actor = require_actor(actor)
    code = normalize_code(code, what="asset code")
    require_choice(kind, ASSET_KINDS, "asset kind")
    require_choice(tier, TIERS, "tier")
    on = on or date.today()
    with store.write():
        fk_column = _ASSET_FK_COLUMNS.get(kind)
        fk_value: int | None = None
        snapshot = name.strip()
        if ref is not None:
            if fk_column is None:
                raise ValidationError("an 'other' asset cannot reference a railway row")
            fk_value, _ref_code, ref_name = _resolve_asset_ref(store, kind, ref)
            snapshot = snapshot or ref_name
            clash = store.one(
                f"SELECT code FROM sponsorships_assets"  # noqa: S608
                f" WHERE {fk_column} = ?",
                (fk_value,),
            )
            if clash:
                raise ConflictError(
                    f"that {kind} is already registered as asset" f" {clash['code']}"
                )
        snapshot = require_text(snapshot, what="asset name", max_len=160)
        if store.one("SELECT id FROM sponsorships_assets WHERE code = ?", (code,)):
            raise ConflictError(f"sponsorable asset {code} already exists")
        columns: dict[str, int | None] = {
            "locomotive_id": None,
            "vehicle_id": None,
            "station_id": None,
            "structure_id": None,
            "signal_asset_id": None,
        }
        if fk_column is not None:
            columns[fk_column] = fk_value
        asset_id = store.execute(
            "INSERT INTO sponsorships_assets (code, kind, locomotive_id,"
            " vehicle_id, station_id, structure_id, signal_asset_id,"
            " name, tier, status, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                kind,
                columns["locomotive_id"],
                columns["vehicle_id"],
                columns["station_id"],
                columns["structure_id"],
                columns["signal_asset_id"],
                snapshot,
                tier,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "sponsorship.asset.register",
            "sponsorships_assets",
            asset_id,
            {"code": code, "kind": kind, "tier": tier},
        )
        return _asset_view(store, get_asset(store, asset_id), on)


def set_asset_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="status reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_asset(store, ref)
        check_transition(
            "sponsorable asset", str(row["status"]), status, ASSET_STATUSES
        )
        if status == "retired":
            blocking = [
                item
                for item in _occupying(store, int(row["id"]))
                if _occupancy_end(item) >= on and item["status"] in OCCUPYING_STATUSES
            ]
            if blocking:
                raise ConflictError(
                    f"{row['code']} still has agreement"
                    f" {blocking[0]['code']} running to"
                    f" {_occupancy_end(blocking[0]).isoformat()};"
                    " it cannot retire yet"
                )
        store.execute(
            "UPDATE sponsorships_assets SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "sponsorship.asset.status",
            "sponsorships_assets",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _asset_view(store, get_asset(store, int(row["id"])), on)


def list_assets(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    tier: str | None = None,
    availability: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(ASSET_STATUSES), "asset status")
    if kind is not None:
        require_choice(kind, ASSET_KINDS, "asset kind")
    if tier is not None:
        require_choice(tier, TIERS, "tier")
    if availability is not None:
        require_choice(
            availability,
            ("available", "sponsored", "reserved", "retired"),
            "availability",
        )
    on = on or date.today()
    views = [
        _asset_view(store, row, on)
        for row in store.all("SELECT * FROM sponsorships_assets ORDER BY code")
    ]
    return [
        view
        for view in views
        if (status is None or view["status"] == status)
        and (kind is None or view["kind"] == kind)
        and (tier is None or view["tier"] == tier)
        and (availability is None or view["availability"] == availability)
    ]


def show_asset(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_asset(store, ref)
    view = _asset_view(store, row, on)
    view["agreements"] = [
        _agreement_view(store, item, on, detail=False)
        for item in store.all(
            "SELECT * FROM sponsorships_agreements WHERE asset_id = ?"
            " ORDER BY starts_on, id",
            (row["id"],),
        )
    ]
    return view


def _sponsor_totals(store: Store, sponsor_id: int, on: date) -> dict[str, int]:
    agreements = store.all(
        "SELECT * FROM sponsorships_agreements WHERE sponsor_id = ?",
        (sponsor_id,),
    )
    annualised = sum(
        int(item["annual_fee_cents"])
        for item in agreements
        if item["status"] in LIVE_STATUSES
        and _parse_stored(item["starts_on"]) <= on <= _parse_stored(item["ends_on"])
    )
    paid = store.one(
        "SELECT COALESCE(SUM(p.amount_cents), 0) AS total"
        " FROM sponsorships_payments p"
        " JOIN sponsorships_instalments i ON i.id = p.instalment_id"
        " JOIN sponsorships_agreements a ON a.id = i.agreement_id"
        " WHERE a.sponsor_id = ?",
        (sponsor_id,),
    )
    overdue_cents = 0
    for item in agreements:
        for instalment in _instalment_views(store, item, on):
            if instalment["status"] == "overdue":
                overdue_cents += int(instalment["balance_cents"])
    return {
        "agreements": len(agreements),
        "annualised_cents": annualised,
        "paid_cents": int(paid["total"]) if paid else 0,
        "overdue_cents": overdue_cents,
    }


def _sponsor_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    customer = None
    if row["customer_id"] is not None:
        customer = get_customer(store, int(row["customer_id"]))["code"]
    totals = _sponsor_totals(store, int(row["id"]), on)
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "kind": row["kind"],
        "contact_name": row["contact_name"],
        "contact_email": row["contact_email"],
        "contact_phone": row["contact_phone"],
        "customer": customer,
        "status": row["status"],
        "agreements": totals["agreements"],
        "annualised_cents": totals["annualised_cents"],
        "annualised": format_money(totals["annualised_cents"]),
        "paid_cents": totals["paid_cents"],
        "overdue_cents": totals["overdue_cents"],
        "notes": row["notes"],
    }


def add_sponsor(
    store: Store,
    actor: str | None,
    *,
    name: str,
    kind: str = "company",
    contact_name: str = "",
    contact_email: str = "",
    contact_phone: str = "",
    customer_ref: Ref | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    name = require_text(name, what="sponsor name", max_len=160)
    require_choice(kind, SPONSOR_KINDS, "sponsor kind")
    email = contact_email.strip()
    if email and not _EMAIL_RE.match(email):
        raise ValidationError(f"invalid contact email: {contact_email!r}")
    if len(contact_phone.strip()) > 40:
        raise ValidationError("contact phone is longer than 40 characters")
    on = on or date.today()
    with store.write():
        customer_id: int | None = None
        if customer_ref is not None:
            customer = get_customer(store, customer_ref)
            if customer["status"] != "active":
                raise ConflictError(
                    f"customer {customer['code']} is blocked and cannot"
                    " be linked to a sponsor"
                )
            customer_id = int(customer["id"])
        code = next_code(store, "sponsorships_sponsors", "SPNS")
        sponsor_id = store.execute(
            "INSERT INTO sponsorships_sponsors (code, name, kind,"
            " contact_name, contact_email, contact_phone, customer_id,"
            " status, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                kind,
                contact_name.strip()[:120],
                email,
                contact_phone.strip(),
                customer_id,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "sponsorship.sponsor.add",
            "sponsorships_sponsors",
            sponsor_id,
            {"code": code, "kind": kind},
        )
        return _sponsor_view(store, get_sponsor(store, sponsor_id), on)


def set_sponsor_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="status reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_sponsor(store, ref)
        check_transition("sponsor", str(row["status"]), status, SPONSOR_STATUSES)
        if status == "inactive":
            live = store.all(
                "SELECT * FROM sponsorships_agreements"
                " WHERE sponsor_id = ? AND status IN"
                " ('draft', 'active', 'renewed') AND ends_on >= ?"
                " ORDER BY ends_on",
                (row["id"], on.isoformat()),
            )
            if live:
                raise ConflictError(
                    f"sponsor {row['code']} still holds agreement"
                    f" {live[0]['code']} to {live[0]['ends_on']};"
                    " terminate or let it expire first"
                )
        store.execute(
            "UPDATE sponsorships_sponsors SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "sponsorship.sponsor.status",
            "sponsorships_sponsors",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _sponsor_view(store, get_sponsor(store, int(row["id"])), on)


def list_sponsors(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(SPONSOR_STATUSES), "sponsor status")
    if kind is not None:
        require_choice(kind, SPONSOR_KINDS, "sponsor kind")
    on = on or date.today()
    return [
        _sponsor_view(store, row, on)
        for row in store.all("SELECT * FROM sponsorships_sponsors ORDER BY code")
        if (status is None or row["status"] == status)
        and (kind is None or row["kind"] == kind)
    ]


def show_sponsor(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_sponsor(store, ref)
    view = _sponsor_view(store, row, on)
    view["agreement_list"] = [
        _agreement_view(store, item, on, detail=False)
        for item in store.all(
            "SELECT * FROM sponsorships_agreements WHERE sponsor_id = ?"
            " ORDER BY starts_on, id",
            (row["id"],),
        )
    ]
    return view


def _schedule(
    starts_on: date, years: int, annual_fee_cents: int, cycle: str
) -> list[tuple[date, int]]:
    """Instalment (due date, amount) pairs splitting the total exactly."""
    per_year = 1 if cycle == "annual" else 4
    count = years * per_year
    total = annual_fee_cents * years
    base, remainder = divmod(total, count)
    schedule = []
    for seq in range(count):
        if cycle == "annual":
            due = add_years(starts_on, seq)
        else:
            due = add_months(starts_on, 3 * seq)
        schedule.append((due, base + (1 if seq < remainder else 0)))
    return schedule


def _instalment_paid(store: Store, instalment_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM sponsorships_payments WHERE instalment_id = ?",
        (instalment_id,),
    )
    return int(row["total"]) if row else 0


def _instalment_status(
    agreement: dict[str, Any], row: dict[str, Any], paid: int, on: date
) -> str:
    if agreement["status"] == "cancelled":
        return "void"
    if (
        agreement["status"] == "terminated"
        and agreement["terminated_on"]
        and str(row["due_on"]) > str(agreement["terminated_on"])
    ):
        return "void"
    balance = int(row["amount_cents"]) - paid
    if balance <= 0:
        return "paid"
    if agreement["status"] == "draft":
        # A draft owes its first instalment before activation, but
        # nothing is overdue until the agreement is live.
        return "part_paid" if paid > 0 else "due"
    if str(row["due_on"]) < on.isoformat():
        return "overdue"
    if paid > 0:
        return "part_paid"
    if str(row["due_on"]) == on.isoformat():
        return "due"
    return "scheduled"


def _instalment_views(
    store: Store, agreement: dict[str, Any], on: date
) -> list[dict[str, Any]]:
    views = []
    for row in store.all(
        "SELECT * FROM sponsorships_instalments WHERE agreement_id = ?" " ORDER BY seq",
        (agreement["id"],),
    ):
        paid = _instalment_paid(store, int(row["id"]))
        balance = int(row["amount_cents"]) - paid
        status = _instalment_status(agreement, row, paid, on)
        views.append(
            {
                "id": row["id"],
                "code": row["code"],
                "agreement": agreement["code"],
                "seq": row["seq"],
                "due_on": row["due_on"],
                "amount_cents": row["amount_cents"],
                "amount": format_money(int(row["amount_cents"])),
                "paid_cents": paid,
                "balance_cents": balance,
                "status": status,
                "days_overdue": (
                    (on - _parse_stored(row["due_on"])).days
                    if status == "overdue"
                    else 0
                ),
            }
        )
    return views


def _agreement_money(store: Store, row: dict[str, Any], on: date) -> dict[str, int]:
    instalments = _instalment_views(store, row, on)
    return {
        "total_cents": int(row["annual_fee_cents"]) * int(row["years"]),
        "paid_cents": sum(int(i["paid_cents"]) for i in instalments),
        "outstanding_cents": sum(
            int(i["balance_cents"]) for i in instalments if i["status"] != "void"
        ),
        "overdue_cents": sum(
            int(i["balance_cents"]) for i in instalments if i["status"] == "overdue"
        ),
        "overdue_instalments": sum(1 for i in instalments if i["status"] == "overdue"),
        "void_cents": sum(
            int(i["balance_cents"]) for i in instalments if i["status"] == "void"
        ),
    }


def _benefit_years(store: Store, row: dict[str, Any], on: date) -> list[dict[str, Any]]:
    """Allowance, use and remainder for every agreement year."""
    allowance = benefit_allowance(int(row["annual_fee_cents"]))
    starts_on = _parse_stored(row["starts_on"])
    years = []
    for year in range(1, int(row["years"]) + 1):
        used = {kind: 0 for kind in BENEFIT_KINDS}
        for use in store.all(
            "SELECT kind, SUM(quantity) AS total"
            " FROM sponsorships_benefit_uses"
            " WHERE agreement_id = ? AND agreement_year = ?"
            " GROUP BY kind",
            (row["id"], year),
        ):
            used[str(use["kind"])] = int(use["total"])
        years.append(
            {
                "year": year,
                "starts_on": add_years(starts_on, year - 1).isoformat(),
                "ends_on": term_end(add_years(starts_on, year - 1), 1).isoformat(),
                "allowance": dict(allowance),
                "used": used,
                "remaining": {
                    kind: allowance[kind] - used[kind] for kind in BENEFIT_KINDS
                },
                "current": (
                    add_years(starts_on, year - 1)
                    <= on
                    <= term_end(add_years(starts_on, year - 1), 1)
                ),
            }
        )
    return years


def _current_plaque(store: Store, agreement_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM sponsorships_plaques WHERE agreement_id = ?"
        " AND status = 'installed' ORDER BY id DESC",
        (agreement_id,),
    )


def _pending_plaque(store: Store, agreement_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM sponsorships_plaques WHERE agreement_id = ?"
        " AND status IN ('proposed', 'approved') ORDER BY id",
        (agreement_id,),
    )


def _renewal_window(row: dict[str, Any]) -> tuple[date, date]:
    ends_on = _parse_stored(row["ends_on"])
    return (
        ends_on - timedelta(days=RENEWAL_EARLY_DAYS),
        ends_on + timedelta(days=RENEWAL_LATE_DAYS),
    )


def _agreement_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = True
) -> dict[str, Any]:
    sponsor = get_sponsor(store, int(row["sponsor_id"]))
    asset = get_asset(store, int(row["asset_id"]))
    money = _agreement_money(store, row, on)
    derived = _derived_status(row, on)
    starts_on = _parse_stored(row["starts_on"])
    ends_on = _parse_stored(row["ends_on"])
    window_start, window_end = _renewal_window(row)
    successor = store.one(
        "SELECT code FROM sponsorships_agreements"
        " WHERE predecessor_id = ? ORDER BY id",
        (row["id"],),
    )
    predecessor = None
    if row["predecessor_id"] is not None:
        predecessor = get_agreement(store, int(row["predecessor_id"]))["code"]
    plaque = _current_plaque(store, int(row["id"]))
    pending = _pending_plaque(store, int(row["id"]))
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "sponsor": sponsor["code"],
        "sponsor_name": sponsor["name"],
        "asset": asset["code"],
        "asset_name": asset["name"],
        "asset_kind": asset["kind"],
        "tier": row["tier"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "years": row["years"],
        "annual_fee_cents": row["annual_fee_cents"],
        "annual_fee": format_money(int(row["annual_fee_cents"])),
        "total_cents": money["total_cents"],
        "total": format_money(money["total_cents"]),
        "billing_cycle": row["billing_cycle"],
        "naming_rights": bool(row["naming_rights"]),
        "display_name": row["display_name"],
        "name_on_board": (
            bool(row["naming_rights"])
            or int(row["annual_fee_cents"]) >= NAME_ON_BOARD_FEE_CENTS
        ),
        "status": row["status"],
        "derived_status": derived,
        "signed_on": row["signed_on"],
        "activated_on": row["activated_on"],
        "terminated_on": row["terminated_on"],
        "termination_kind": row["termination_kind"],
        "termination_reason": row["termination_reason"],
        "termination_fee_cents": row["termination_fee_cents"],
        "cancel_reason": row["cancel_reason"],
        "paid_cents": money["paid_cents"],
        "outstanding_cents": money["outstanding_cents"],
        "overdue_cents": money["overdue_cents"],
        "overdue_instalments": money["overdue_instalments"],
        "days_remaining": max(0, (ends_on - on).days)
        if derived in LIVE_STATUSES
        else 0,
        "in_term": starts_on <= on <= ends_on,
        "renewal_window": [window_start.isoformat(), window_end.isoformat()],
        "renewable": (
            derived in ("active", "expired")
            and window_start <= on <= window_end
            and successor is None
        ),
        "predecessor": predecessor,
        "successor": successor["code"] if successor else None,
        "plaque_text": plaque["text"] if plaque else None,
        "pending_plaque": pending["code"] if pending else None,
    }
    if detail:
        view["instalments"] = _instalment_views(store, row, on)
        view["benefit_years"] = _benefit_years(store, row, on)
        view["plaques"] = [
            _plaque_view(item)
            for item in store.all(
                "SELECT * FROM sponsorships_plaques"
                " WHERE agreement_id = ? ORDER BY id",
                (row["id"],),
            )
        ]
        view["benefit_uses"] = list_benefit_uses(store, agreement_ref=int(row["id"]))
    return view


def _create_agreement(
    store: Store,
    actor: str,
    *,
    sponsor: dict[str, Any],
    asset: dict[str, Any],
    starts_on: date,
    years: int,
    billing_cycle: str,
    naming_rights: bool,
    display_name: str,
    predecessor_id: int | None,
    on: date,
) -> dict[str, Any]:
    """Insert a draft agreement plus its schedule; caller holds write."""
    tier = str(asset["tier"])
    low, high = TERM_YEARS[tier]
    years = require_int_range(years, what=f"{tier} term years", low=low, high=high)
    require_choice(billing_cycle, BILLING_CYCLES, "billing cycle")
    if naming_rights and tier != "exclusive":
        raise ValidationError("naming rights come only with an exclusive sponsorship")
    display_name = display_name.strip()
    if naming_rights:
        display_name = require_text(display_name, what="display name", max_len=120)
    elif display_name:
        raise ValidationError("a display name needs naming rights on the agreement")
    ends_on = term_end(starts_on, years)
    _check_exclusivity(store, asset, int(sponsor["id"]), starts_on, ends_on)
    fee = annual_rate_cents(str(asset["kind"]), tier)
    code = next_code(store, "sponsorships_agreements", "SPAG")
    agreement_id = store.execute(
        "INSERT INTO sponsorships_agreements (code, sponsor_id,"
        " asset_id, predecessor_id, tier, starts_on, ends_on, years,"
        " annual_fee_cents, billing_cycle, naming_rights,"
        " display_name, status, signed_on, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?)",
        (
            code,
            sponsor["id"],
            asset["id"],
            predecessor_id,
            tier,
            starts_on.isoformat(),
            ends_on.isoformat(),
            years,
            fee,
            billing_cycle,
            1 if naming_rights else 0,
            display_name,
            on.isoformat(),
            now_iso(),
        ),
    )
    for seq, (due_on, amount) in enumerate(
        _schedule(starts_on, years, fee, billing_cycle), start=1
    ):
        store.execute(
            "INSERT INTO sponsorships_instalments (code, agreement_id,"
            " seq, due_on, amount_cents, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                next_code(store, "sponsorships_instalments", "SPIN"),
                agreement_id,
                seq,
                due_on.isoformat(),
                amount,
                now_iso(),
            ),
        )
    store.audit(
        actor,
        "sponsorship.agreement.create",
        "sponsorships_agreements",
        agreement_id,
        {
            "code": code,
            "sponsor": sponsor["code"],
            "asset": asset["code"],
            "annual_fee_cents": fee,
            "years": years,
        },
    )
    return get_agreement(store, agreement_id)


def create_agreement(
    store: Store,
    actor: str | None,
    *,
    sponsor_ref: Ref,
    asset_ref: Ref,
    starts_on: date,
    years: int,
    billing_cycle: str = "annual",
    naming_rights: bool = False,
    display_name: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if starts_on < on:
        raise ValidationError(
            f"a sponsorship cannot start in the past ({starts_on} < {on})"
        )
    with store.write():
        sponsor = get_sponsor(store, sponsor_ref)
        asset = get_asset(store, asset_ref)
        if sponsor["status"] != "active":
            raise ConflictError(f"sponsor {sponsor['code']} is inactive")
        if asset["status"] != "active":
            raise ConflictError(f"asset {asset['code']} is retired")
        row = _create_agreement(
            store,
            actor,
            sponsor=sponsor,
            asset=asset,
            starts_on=starts_on,
            years=years,
            billing_cycle=billing_cycle,
            naming_rights=naming_rights,
            display_name=display_name,
            predecessor_id=None,
            on=on,
        )
        return _agreement_view(store, row, on)


def activate_agreement(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Draft -> active, gated on the first instalment being paid."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_agreement(store, ref)
        check_transition(
            "sponsorship agreement",
            str(row["status"]),
            "active",
            AGREEMENT_STATUSES,
        )
        if on > _parse_stored(row["ends_on"]):
            raise ConflictError(
                f"agreement {row['code']} ended on {row['ends_on']};"
                " it can no longer activate"
            )
        sponsor = get_sponsor(store, int(row["sponsor_id"]))
        if sponsor["status"] != "active":
            raise ConflictError(f"sponsor {sponsor['code']} is inactive")
        asset = get_asset(store, int(row["asset_id"]))
        if asset["status"] != "active":
            raise ConflictError(f"asset {asset['code']} is retired")
        first = _instalment_views(store, row, on)[0]
        if first["status"] != "paid":
            raise ConflictError(
                f"first instalment {first['code']} is not paid in full"
                f" ({format_money(int(first['balance_cents']))} still"
                " owing); the agreement cannot activate"
            )
        store.execute(
            "UPDATE sponsorships_agreements SET status = 'active',"
            " activated_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "sponsorship.agreement.activate",
            "sponsorships_agreements",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _agreement_view(store, get_agreement(store, int(row["id"])), on)


def cancel_agreement(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_agreement(store, ref)
        check_transition(
            "sponsorship agreement",
            str(row["status"]),
            "cancelled",
            AGREEMENT_STATUSES,
        )
        store.execute(
            "UPDATE sponsorships_agreements SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        if row["predecessor_id"] is not None:
            predecessor = get_agreement(store, int(row["predecessor_id"]))
            if predecessor["status"] == "renewed":
                restored = (
                    "expired"
                    if _parse_stored(predecessor["ends_on"]) < on
                    else "active"
                )
                store.execute(
                    "UPDATE sponsorships_agreements SET status = ?" " WHERE id = ?",
                    (restored, predecessor["id"]),
                )
        store.audit(
            actor,
            "sponsorship.agreement.cancel",
            "sponsorships_agreements",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _agreement_view(store, get_agreement(store, int(row["id"])), on)


def termination_fee_cents(row: dict[str, Any], terminated_on: date) -> int:
    """Quarter of the pro-rata remaining value, rounded up."""
    starts_on = _parse_stored(row["starts_on"])
    ends_on = _parse_stored(row["ends_on"])
    total_days = (ends_on - starts_on).days + 1
    remaining_days = max(0, (ends_on - terminated_on).days)
    total = int(row["annual_fee_cents"]) * int(row["years"])
    numerator = total * remaining_days * TERMINATION_FEE_PERCENT
    denominator = total_days * 100
    return -(-numerator // denominator)


def terminate_agreement(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, TERMINATION_KINDS, "termination kind")
    reason = require_text(reason, what="termination reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_agreement(store, ref)
        check_transition(
            "sponsorship agreement",
            str(row["status"]),
            "terminated",
            AGREEMENT_STATUSES,
        )
        if _derived_status(row, on) == "expired":
            raise ConflictError(
                f"agreement {row['code']} already expired on" f" {row['ends_on']}"
            )
        successor = store.one(
            "SELECT code FROM sponsorships_agreements"
            " WHERE predecessor_id = ? AND status = 'draft'",
            (row["id"],),
        )
        if successor:
            raise ConflictError(
                f"agreement {row['code']} has renewal"
                f" {successor['code']} drafted; cancel the renewal"
                " before terminating"
            )
        if kind == "non_payment":
            worst = max(
                (
                    int(i["days_overdue"])
                    for i in _instalment_views(store, row, on)
                    if i["status"] == "overdue"
                ),
                default=0,
            )
            if worst <= GRACE_DAYS:
                raise ConflictError(
                    "termination for non-payment needs an instalment"
                    f" more than {GRACE_DAYS} days overdue"
                    f" (worst is {worst})"
                )
            fee = 0
        else:
            fee = termination_fee_cents(row, on)
        store.execute(
            "UPDATE sponsorships_agreements SET status = 'terminated',"
            " terminated_on = ?, termination_kind = ?,"
            " termination_reason = ?, termination_fee_cents = ?"
            " WHERE id = ?",
            (on.isoformat(), kind, reason, fee, row["id"]),
        )
        store.audit(
            actor,
            "sponsorship.agreement.terminate",
            "sponsorships_agreements",
            int(row["id"]),
            {"code": row["code"], "kind": kind, "fee_cents": fee},
        )
        return _agreement_view(store, get_agreement(store, int(row["id"])), on)


def expire_agreements(
    store: Store, actor: str | None, *, on: date | None = None
) -> dict[str, Any]:
    """Materialise expiry for live agreements whose term has ended."""
    actor = require_actor(actor)
    on = on or date.today()
    expired: list[str] = []
    with store.write():
        for row in store.all(
            "SELECT * FROM sponsorships_agreements"
            " WHERE status = 'active' AND ends_on < ? ORDER BY ends_on",
            (on.isoformat(),),
        ):
            store.execute(
                "UPDATE sponsorships_agreements SET status = 'expired'" " WHERE id = ?",
                (row["id"],),
            )
            store.audit(
                actor,
                "sponsorship.agreement.expire",
                "sponsorships_agreements",
                int(row["id"]),
                {"code": row["code"], "ends_on": row["ends_on"]},
            )
            expired.append(str(row["code"]))
    return {"on": on.isoformat(), "expired": expired, "count": len(expired)}


def renew_agreement(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    years: int | None = None,
    billing_cycle: str | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Draft a successor starting the day after this term ends."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_agreement(store, ref)
        derived = _derived_status(row, on)
        if derived not in ("active", "expired"):
            raise ConflictError(
                f"agreement {row['code']} is {derived}; only an active"
                " or expired agreement can renew"
            )
        window_start, window_end = _renewal_window(row)
        if on < window_start:
            raise ConflictError(
                f"agreement {row['code']} cannot renew before"
                f" {window_start.isoformat()}"
                f" ({RENEWAL_EARLY_DAYS} days before expiry)"
            )
        if on > window_end:
            raise ConflictError(
                f"the renewal window for {row['code']} closed on"
                f" {window_end.isoformat()}; sign a new agreement"
            )
        existing = store.one(
            "SELECT code FROM sponsorships_agreements"
            " WHERE predecessor_id = ? AND status <> 'cancelled'",
            (row["id"],),
        )
        if existing:
            raise ConflictError(
                f"agreement {row['code']} already renewed as" f" {existing['code']}"
            )
        sponsor = get_sponsor(store, int(row["sponsor_id"]))
        if sponsor["status"] != "active":
            raise ConflictError(f"sponsor {sponsor['code']} is inactive")
        asset = get_asset(store, int(row["asset_id"]))
        if asset["status"] != "active":
            raise ConflictError(f"asset {asset['code']} is retired")
        successor = _create_agreement(
            store,
            actor,
            sponsor=sponsor,
            asset=asset,
            starts_on=_parse_stored(row["ends_on"]) + timedelta(days=1),
            years=int(row["years"]) if years is None else years,
            billing_cycle=billing_cycle or str(row["billing_cycle"]),
            naming_rights=bool(row["naming_rights"]),
            display_name=str(row["display_name"]),
            predecessor_id=int(row["id"]),
            on=on,
        )
        store.execute(
            "UPDATE sponsorships_agreements SET status = 'renewed'" " WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "sponsorship.agreement.renew",
            "sponsorships_agreements",
            int(row["id"]),
            {"code": row["code"], "successor": successor["code"]},
        )
        return _agreement_view(store, successor, on)


def list_agreements(
    store: Store,
    *,
    status: str | None = None,
    sponsor_ref: Ref | None = None,
    asset_ref: Ref | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(AGREEMENT_STATUSES), "agreement status")
    on = on or date.today()
    sponsor_id = (
        int(get_sponsor(store, sponsor_ref)["id"]) if sponsor_ref is not None else None
    )
    asset_id = int(get_asset(store, asset_ref)["id"]) if asset_ref is not None else None
    views = [
        _agreement_view(store, row, on, detail=False)
        for row in store.all(
            "SELECT * FROM sponsorships_agreements" " ORDER BY starts_on, id"
        )
        if (sponsor_id is None or int(row["sponsor_id"]) == sponsor_id)
        and (asset_id is None or int(row["asset_id"]) == asset_id)
    ]
    return [
        view
        for view in views
        if (status is None or view["derived_status"] == status)
        and (not overdue_only or int(view["overdue_cents"]) > 0)
    ]


def show_agreement(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _agreement_view(store, get_agreement(store, ref), on)


def record_payment(
    store: Store,
    actor: str | None,
    instalment_ref: Ref,
    *,
    amount_cents: int,
    method: str = "bank_transfer",
    reference: str = "",
    paid_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(method, PAYMENT_METHODS, "payment method")
    amount_cents = require_int_range(
        amount_cents, what="payment amount", low=1, high=1_000_000_000
    )
    on = on or date.today()
    paid_on = paid_on or on
    if paid_on > on:
        raise ValidationError("a payment cannot be dated in the future")
    with store.write():
        instalment = get_instalment(store, instalment_ref)
        agreement = get_agreement(store, int(instalment["agreement_id"]))
        status = _instalment_status(
            agreement,
            instalment,
            _instalment_paid(store, int(instalment["id"])),
            on,
        )
        if status == "void":
            raise ConflictError(
                f"instalment {instalment['code']} is void"
                f" (agreement {agreement['code']} is"
                f" {agreement['status']})"
            )
        balance = int(instalment["amount_cents"]) - _instalment_paid(
            store, int(instalment["id"])
        )
        if amount_cents > balance:
            raise ConflictError(
                f"payment of {format_money(amount_cents)} overpays"
                f" instalment {instalment['code']}"
                f" ({format_money(balance)} owing)"
            )
        code = next_code(store, "sponsorships_payments", "SPPY")
        payment_id = store.execute(
            "INSERT INTO sponsorships_payments (code, instalment_id,"
            " amount_cents, paid_on, method, reference, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                instalment["id"],
                amount_cents,
                paid_on.isoformat(),
                method,
                reference.strip()[:120],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "sponsorship.payment.record",
            "sponsorships_payments",
            payment_id,
            {
                "code": code,
                "instalment": instalment["code"],
                "amount_cents": amount_cents,
            },
        )
        view = [
            item
            for item in _instalment_views(store, agreement, on)
            if item["id"] == instalment["id"]
        ][0]
        view["payment"] = code
        return view


def list_instalments(
    store: Store,
    *,
    agreement_ref: Ref | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(
            status,
            ("scheduled", "due", "part_paid", "paid", "overdue", "void"),
            "instalment status",
        )
    on = on or date.today()
    if agreement_ref is not None:
        agreements = [get_agreement(store, agreement_ref)]
    else:
        agreements = store.all(
            "SELECT * FROM sponsorships_agreements ORDER BY starts_on, id"
        )
    views: list[dict[str, Any]] = []
    for agreement in agreements:
        views.extend(_instalment_views(store, agreement, on))
    return [view for view in views if status is None or view["status"] == status]


def _plaque_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "agreement_id": row["agreement_id"],
        "text": row["text"],
        "status": row["status"],
        "proposer": row["proposer"],
        "proposed_on": row["proposed_on"],
        "approver": row["approver"],
        "decided_on": row["decided_on"],
        "decision_reason": row["decision_reason"],
        "installed_on": row["installed_on"],
    }


def propose_plaque(
    store: Store,
    actor: str | None,
    agreement_ref: Ref,
    *,
    text: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    text = require_text(text, what="plaque text", max_len=PLAQUE_MAX_CHARS)
    if len(text) < PLAQUE_MIN_CHARS:
        raise ValidationError(
            f"plaque text is shorter than {PLAQUE_MIN_CHARS} characters"
        )
    on = on or date.today()
    with store.write():
        agreement = get_agreement(store, agreement_ref)
        derived = _derived_status(agreement, on)
        if derived not in ("draft", "active", "renewed"):
            raise ConflictError(
                f"agreement {agreement['code']} is {derived}; a plaque"
                " can only be proposed on a draft or active agreement"
            )
        if (
            agreement["naming_rights"]
            and str(agreement["display_name"]).lower() not in text.lower()
        ):
            raise ValidationError(
                "a naming-rights plaque must carry the display name"
                f" {agreement['display_name']!r}"
            )
        pending = _pending_plaque(store, int(agreement["id"]))
        if pending:
            raise ConflictError(
                f"plaque {pending['code']} is already"
                f" {pending['status']} on {agreement['code']};"
                " decide or install it first"
            )
        code = next_code(store, "sponsorships_plaques", "SPPL")
        plaque_id = store.execute(
            "INSERT INTO sponsorships_plaques (code, agreement_id, text,"
            " status, proposer, proposed_on, created_at)"
            " VALUES (?, ?, ?, 'proposed', ?, ?, ?)",
            (code, agreement["id"], text, actor, on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "sponsorship.plaque.propose",
            "sponsorships_plaques",
            plaque_id,
            {"code": code, "agreement": agreement["code"]},
        )
        view = _plaque_view(get_plaque(store, plaque_id))
        view["agreement"] = agreement["code"]
        return view


def _decide_plaque(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    approve: bool,
    reason: str,
    on: date | None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if not approve:
        reason = require_text(reason, what="rejection reason", max_len=300)
    with store.write():
        row = get_plaque(store, ref)
        target = "approved" if approve else "rejected"
        check_transition("plaque", str(row["status"]), target, PLAQUE_STATUSES)
        if actor == row["proposer"]:
            raise ConflictError(
                "the plaque proposer cannot decide their own proposal;"
                " a different actor must approve or reject it"
            )
        if on < _parse_stored(row["proposed_on"]):
            raise ValidationError(
                "a plaque cannot be decided before" " it was proposed"
            )
        store.execute(
            "UPDATE sponsorships_plaques SET status = ?, approver = ?,"
            " decided_on = ?, decision_reason = ? WHERE id = ?",
            (target, actor, on.isoformat(), reason.strip()[:300], row["id"]),
        )
        agreement = get_agreement(store, int(row["agreement_id"]))
        store.audit(
            actor,
            f"sponsorship.plaque.{target}",
            "sponsorships_plaques",
            int(row["id"]),
            {"code": row["code"], "agreement": agreement["code"]},
        )
        view = _plaque_view(get_plaque(store, int(row["id"])))
        view["agreement"] = agreement["code"]
        return view


def approve_plaque(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    return _decide_plaque(store, actor, ref, approve=True, reason=reason, on=on)


def reject_plaque(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    return _decide_plaque(store, actor, ref, approve=False, reason=reason, on=on)


def install_plaque(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Approved -> installed, only while the agreement is live in term."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_plaque(store, ref)
        check_transition("plaque", str(row["status"]), "installed", PLAQUE_STATUSES)
        agreement = get_agreement(store, int(row["agreement_id"]))
        if agreement["status"] not in LIVE_STATUSES or not (
            _parse_stored(agreement["starts_on"])
            <= on
            <= _parse_stored(agreement["ends_on"])
        ):
            raise ConflictError(
                f"agreement {agreement['code']} is"
                f" {_derived_status(agreement, on)}; a plaque installs"
                " only while the sponsorship is live inside its term"
            )
        previous = _current_plaque(store, int(agreement["id"]))
        if previous:
            store.execute(
                "UPDATE sponsorships_plaques SET status = 'superseded'" " WHERE id = ?",
                (previous["id"],),
            )
        store.execute(
            "UPDATE sponsorships_plaques SET status = 'installed',"
            " installed_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "sponsorship.plaque.install",
            "sponsorships_plaques",
            int(row["id"]),
            {
                "code": row["code"],
                "agreement": agreement["code"],
                "superseded": previous["code"] if previous else None,
            },
        )
        view = _plaque_view(get_plaque(store, int(row["id"])))
        view["agreement"] = agreement["code"]
        return view


def list_plaques(
    store: Store,
    *,
    agreement_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(PLAQUE_STATUSES), "plaque status")
    agreement_id = (
        int(get_agreement(store, agreement_ref)["id"])
        if agreement_ref is not None
        else None
    )
    views = []
    for row in store.all(
        "SELECT p.*, a.code AS agreement_code FROM sponsorships_plaques p"
        " JOIN sponsorships_agreements a ON a.id = p.agreement_id"
        " ORDER BY p.id"
    ):
        if agreement_id is not None and int(row["agreement_id"]) != agreement_id:
            continue
        if status is not None and row["status"] != status:
            continue
        view = _plaque_view(row)
        view["agreement"] = row["agreement_code"]
        views.append(view)
    return views


def record_benefit_use(
    store: Store,
    actor: str | None,
    agreement_ref: Ref,
    *,
    kind: str,
    quantity: int = 1,
    used_on: date | None = None,
    guest_name: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Consume annual benefit allowance; unused years never roll over."""
    actor = require_actor(actor)
    require_choice(kind, BENEFIT_KINDS, "benefit kind")
    quantity = require_int_range(quantity, what="benefit quantity", low=1, high=100)
    on = on or date.today()
    used_on = used_on or on
    if used_on > on:
        raise ValidationError("benefit use cannot be recorded in advance")
    with store.write():
        agreement = get_agreement(store, agreement_ref)
        starts_on = _parse_stored(agreement["starts_on"])
        ends_on = _parse_stored(agreement["ends_on"])
        if agreement["status"] not in LIVE_STATUSES:
            raise ConflictError(
                f"agreement {agreement['code']} is"
                f" {_derived_status(agreement, on)}; benefits need a"
                " live sponsorship"
            )
        if not starts_on <= used_on <= ends_on:
            raise ConflictError(
                f"benefit use on {used_on} is outside the term"
                f" {starts_on} to {ends_on}"
            )
        year = agreement_year_on(starts_on, used_on)
        allowance = benefit_allowance(int(agreement["annual_fee_cents"]))[kind]
        used_row = store.one(
            "SELECT COALESCE(SUM(quantity), 0) AS total"
            " FROM sponsorships_benefit_uses WHERE agreement_id = ?"
            " AND agreement_year = ? AND kind = ?",
            (agreement["id"], year, kind),
        )
        used = int(used_row["total"]) if used_row else 0
        if used + quantity > allowance:
            raise ConflictError(
                f"{kind} allowance for agreement year {year} is"
                f" {allowance} and {used} already used;"
                f" {quantity} more would overuse it"
                " (unused allowance does not roll over)"
            )
        code = next_code(store, "sponsorships_benefit_uses", "SPBU")
        use_id = store.execute(
            "INSERT INTO sponsorships_benefit_uses (code, agreement_id,"
            " kind, quantity, used_on, agreement_year, guest_name,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                agreement["id"],
                kind,
                quantity,
                used_on.isoformat(),
                year,
                guest_name.strip()[:120],
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "sponsorship.benefit.use",
            "sponsorships_benefit_uses",
            use_id,
            {
                "code": code,
                "agreement": agreement["code"],
                "kind": kind,
                "quantity": quantity,
                "agreement_year": year,
            },
        )
        return {
            "id": use_id,
            "code": code,
            "agreement": agreement["code"],
            "kind": kind,
            "quantity": quantity,
            "used_on": used_on.isoformat(),
            "agreement_year": year,
            "allowance": allowance,
            "used": used + quantity,
            "remaining": allowance - used - quantity,
            "guest_name": guest_name.strip()[:120],
        }


def list_benefit_uses(
    store: Store,
    *,
    agreement_ref: Ref | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, BENEFIT_KINDS, "benefit kind")
    agreement_id = (
        int(get_agreement(store, agreement_ref)["id"])
        if agreement_ref is not None
        else None
    )
    views = []
    for row in store.all(
        "SELECT u.*, a.code AS agreement_code"
        " FROM sponsorships_benefit_uses u"
        " JOIN sponsorships_agreements a ON a.id = u.agreement_id"
        " ORDER BY u.used_on, u.id"
    ):
        if agreement_id is not None and int(row["agreement_id"]) != agreement_id:
            continue
        if kind is not None and row["kind"] != kind:
            continue
        views.append(
            {
                "id": row["id"],
                "code": row["code"],
                "agreement": row["agreement_code"],
                "kind": row["kind"],
                "quantity": row["quantity"],
                "used_on": row["used_on"],
                "agreement_year": row["agreement_year"],
                "guest_name": row["guest_name"],
                "notes": row["notes"],
            }
        )
    return views


def due_list(
    store: Store, *, on: date | None = None, within_days: int = EXPIRING_SOON_DAYS
) -> dict[str, Any]:
    on = on or date.today()
    within_days = require_int_range(within_days, what="within_days", low=0, high=3650)
    horizon = on + timedelta(days=within_days)
    agreements = list_agreements(store, on=on)
    overdue = [
        {
            "instalment": item["code"],
            "agreement": item["agreement"],
            "due_on": item["due_on"],
            "balance_cents": item["balance_cents"],
            "days_overdue": item["days_overdue"],
            "termination_eligible": int(item["days_overdue"]) > GRACE_DAYS,
        }
        for item in list_instalments(store, status="overdue", on=on)
    ]
    expiring = [
        {
            "agreement": item["code"],
            "sponsor": item["sponsor"],
            "asset": item["asset"],
            "ends_on": item["ends_on"],
            "days_remaining": item["days_remaining"],
            "renewable": item["renewable"],
        }
        for item in agreements
        if item["derived_status"] in LIVE_STATUSES
        and on.isoformat() <= str(item["ends_on"]) <= horizon.isoformat()
    ]
    awaiting_payment = [
        {
            "agreement": item["code"],
            "sponsor": item["sponsor"],
            "asset": item["asset"],
            "starts_on": item["starts_on"],
            "outstanding_cents": item["outstanding_cents"],
        }
        for item in agreements
        if item["derived_status"] == "draft"
    ]
    plaque_decisions = [
        {
            "plaque": item["code"],
            "agreement": item["agreement"],
            "text": item["text"],
            "proposer": item["proposer"],
            "proposed_on": item["proposed_on"],
        }
        for item in list_plaques(store, status="proposed")
    ]
    plaque_installs = [
        {
            "plaque": item["code"],
            "agreement": item["agreement"],
            "text": item["text"],
            "decided_on": item["decided_on"],
        }
        for item in list_plaques(store, status="approved")
    ]
    lapsing_benefits = []
    for row in store.all(
        "SELECT * FROM sponsorships_agreements"
        " WHERE status IN ('active', 'renewed') ORDER BY id"
    ):
        if not (_parse_stored(row["starts_on"]) <= on <= _parse_stored(row["ends_on"])):
            continue
        for year in _benefit_years(store, row, on):
            if year["current"] and _parse_stored(year["ends_on"]) <= on + timedelta(
                days=30
            ):
                remaining = {
                    kind: qty for kind, qty in year["remaining"].items() if qty > 0
                }
                if remaining:
                    lapsing_benefits.append(
                        {
                            "agreement": row["code"],
                            "agreement_year": year["year"],
                            "year_ends_on": year["ends_on"],
                            "remaining": remaining,
                        }
                    )
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "overdue_instalments": overdue,
        "expiring_agreements": expiring,
        "drafts_awaiting_first_payment": awaiting_payment,
        "plaques_awaiting_decision": plaque_decisions,
        "plaques_awaiting_installation": plaque_installs,
        "benefits_lapsing_soon": lapsing_benefits,
        "count": (
            len(overdue)
            + len(expiring)
            + len(awaiting_payment)
            + len(plaque_decisions)
            + len(plaque_installs)
            + len(lapsing_benefits)
        ),
    }


def report(
    store: Store,
    *,
    on: date | None = None,
    expiring_days: int = EXPIRING_SOON_DAYS,
) -> dict[str, Any]:
    on = on or date.today()
    expiring_days = require_int_range(
        expiring_days, what="expiring_days", low=0, high=3650
    )
    horizon = on + timedelta(days=expiring_days)
    agreements = list_agreements(store, on=on)
    by_status: dict[str, int] = {}
    for item in agreements:
        status = str(item["derived_status"])
        by_status[status] = by_status.get(status, 0) + 1
    live = [
        item
        for item in agreements
        if item["derived_status"] in LIVE_STATUSES and item["in_term"]
    ]
    assets = list_assets(store, on=on)
    by_availability: dict[str, int] = {}
    for asset in assets:
        key = str(asset["availability"])
        by_availability[key] = by_availability.get(key, 0) + 1
    overdue = list_instalments(store, status="overdue", on=on)
    benefit_usage = {kind: 0 for kind in BENEFIT_KINDS}
    for row in store.all(
        "SELECT * FROM sponsorships_agreements" " WHERE status IN ('active', 'renewed')"
    ):
        if not (_parse_stored(row["starts_on"]) <= on <= _parse_stored(row["ends_on"])):
            continue
        for year in _benefit_years(store, row, on):
            if year["current"]:
                for kind in BENEFIT_KINDS:
                    benefit_usage[kind] += int(year["used"][kind])
    return {
        "on": on.isoformat(),
        "assets": len(assets),
        "assets_by_availability": by_availability,
        "available_assets": [
            asset["code"] for asset in assets if asset["availability"] == "available"
        ],
        "sponsors": len(list_sponsors(store, on=on)),
        "agreements": len(agreements),
        "agreements_by_status": by_status,
        "active_agreements": len(live),
        "annualised_income_cents": sum(int(item["annual_fee_cents"]) for item in live),
        "annualised_income": format_money(
            sum(int(item["annual_fee_cents"]) for item in live)
        ),
        "contracted_total_cents": sum(
            int(item["total_cents"])
            for item in agreements
            if item["derived_status"] in ("draft", "active", "renewed")
        ),
        "collected_cents": sum(int(item["paid_cents"]) for item in agreements),
        "outstanding_cents": sum(int(item["outstanding_cents"]) for item in agreements),
        "overdue_instalments": [
            {
                "instalment": item["code"],
                "agreement": item["agreement"],
                "due_on": item["due_on"],
                "balance_cents": item["balance_cents"],
                "days_overdue": item["days_overdue"],
            }
            for item in overdue
        ],
        "overdue_cents": sum(int(i["balance_cents"]) for i in overdue),
        "expiring_within_days": expiring_days,
        "expiring_agreements": [
            {
                "agreement": item["code"],
                "sponsor": item["sponsor"],
                "asset": item["asset"],
                "ends_on": item["ends_on"],
                "annual_fee_cents": item["annual_fee_cents"],
            }
            for item in agreements
            if item["derived_status"] in LIVE_STATUSES
            and on.isoformat() <= str(item["ends_on"]) <= horizon.isoformat()
        ],
        "naming_rights_in_force": [
            {
                "agreement": item["code"],
                "asset": item["asset"],
                "display_name": item["display_name"],
                "ends_on": item["ends_on"],
            }
            for item in live
            if item["naming_rights"]
        ],
        "benefit_usage_current_year": benefit_usage,
        "plaques_pending": len(list_plaques(store, status="proposed"))
        + len(list_plaques(store, status="approved")),
        "termination_fees_cents": sum(
            int(item["termination_fee_cents"]) for item in agreements
        ),
    }
