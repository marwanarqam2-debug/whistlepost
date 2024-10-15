"""Camping coaches: converted carriages let as holiday accommodation.

A camping coach is a carriage parked at a station and let by the
night.  It is registered once against its station (and optionally
the real carriage row it was converted from, validated and unique),
with its berths, bedrooms, facilities and its own seasonal nightly
rates.  Peak season is July and August plus 20 December to
2 January; every other night is off-peak.  A stay is at least two
nights, and at least three when it takes in a peak-season Friday or
Saturday night, and never more than twenty-eight nights.

A booking runs ``enquiry -> reserved -> confirmed -> checked_in ->
checked_out``, with ``cancelled`` reachable before arrival and
``no_show`` once the arrival day has come and gone unclaimed.  An
enquiry is a non-blocking quote: it may sit over other bookings or
a closure and simply reports the clash.  Reserving holds the dates
for seven days (an expired hold is derived from the date, never
stored, and stops blocking); confirming freezes the price -- nights
at the seasonal rates plus per-night child and dog extras -- and
fixes a 25% deposit due within seven days, the balance (the rest of
the price plus a refundable damage hold) due fourteen days before
arrival, or at once when arrival is nearer.  Occupancy is the
half-open interval [check-in, check-out), so one guest's departure
day is the next guest's arrival day; an early departure frees the
nights after it.  Blocking bookings (a live reservation, confirmed
or in residence) and out-of-service closures refuse to overlap each
other in either direction.

Money runs on its own ledger, not the invoice system.  Payments
land against a confirmed booking and may not overpay what is owed
(price plus damage hold, plus any damage beyond the hold after
departure).  Check-in needs the bill settled in full and the coach
turned round: the turnaround raised at the previous departure --
cleaning, linen, gas and water checks, each recorded as it is
done -- must be completed, and no turnaround may be left pending
past its due date.  Check-out records the coach's condition and
any damage charge against the hold; the unspent remainder is the
derived refund, damage beyond the hold stays owed, and a charge
above the approval threshold needs a second actor's name.
Cancellation refunds a tiered share of the price actually paid by
notice given (the damage hold always comes back whole); a no-show
forfeits the price and returns only the hold.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, timedelta
from typing import Any

from .billing import get_customer
from .errors import ConflictError, NotFoundError, TransitionError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .stock import get_vehicle
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import (
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int
HEATING_KINDS = ("none", "electric", "gas", "stove")
CLOSURE_KINDS = ("maintenance", "repair", "inspection", "refurbishment")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "other")
TURNAROUND_TASKS = ("cleaning", "linen", "gas", "water")
COACH_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
BOOKING_STATUSES: dict[str, tuple[str, ...]] = {
    "enquiry": ("reserved", "confirmed", "cancelled"),
    "reserved": ("confirmed", "cancelled"),
    "confirmed": ("checked_in", "cancelled", "no_show"),
    "checked_in": ("checked_out",),
    "checked_out": (),
    "cancelled": (),
    "no_show": (),
}
TURNAROUND_STATUSES: dict[str, tuple[str, ...]] = {
    "pending": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
CLOSURE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("cancelled",),
    "cancelled": (),
}
# Extras and money rules, in cents where they are money.  The child
# and dog rates are frozen onto each booking at confirmation along
# with the coach's seasonal rates, so changing these constants only
# ever prices new confirmations.
CHILD_NIGHT_CENTS = 500
DOG_NIGHT_CENTS = 1_000
MAX_DOGS = 2
DEPOSIT_PERCENT = 25
DAMAGE_HOLD_CENTS = 15_000
DAMAGE_APPROVAL_THRESHOLD_CENTS = 5_000
HOLD_DAYS = 7
DEPOSIT_DUE_DAYS = 7
BALANCE_DUE_DAYS_BEFORE = 14
MIN_STAY_NIGHTS = 2
PEAK_WEEKEND_MIN_NIGHTS = 3
MAX_STAY_NIGHTS = 28
# Cancellation refund tiers: (minimum notice days, percent of the
# price paid that comes back).  Checked from the top tier down; the
# damage hold is always refunded in full on top of this.
CANCELLATION_TIERS: tuple[tuple[int, int], ...] = (
    (56, 100),
    (28, 75),
    (14, 50),
    (7, 25),
    (0, 0),
)
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_TASK_COLUMNS = {
    "cleaning": "cleaned",
    "linen": "linen_changed",
    "gas": "gas_checked",
    "water": "water_checked",
}


def season_for(day: date) -> str:
    """``peak`` in July/August and 20 Dec-2 Jan, else ``off_peak``."""
    if day.month in (7, 8):
        return "peak"
    if (day.month == 12 and day.day >= 20) or (day.month == 1 and day.day <= 2):
        return "peak"
    return "off_peak"


def nights_between(checkin_on: date, checkout_on: date) -> list[date]:
    """Each occupied night of a stay, check-in day first."""
    return [
        checkin_on + timedelta(days=offset)
        for offset in range((checkout_on - checkin_on).days)
    ]


def minimum_stay(checkin_on: date, checkout_on: date) -> int:
    """Shortest stay allowed over these dates.

    Two nights normally; three when the stay takes in a Friday or
    Saturday night in peak season, so peak weekends are not broken
    up by single-night lets either side of them.
    """
    for night in nights_between(checkin_on, checkout_on):
        if season_for(night) == "peak" and night.weekday() in (4, 5):
            return PEAK_WEEKEND_MIN_NIGHTS
    return MIN_STAY_NIGHTS


def quote_price(
    *,
    peak_rate_cents: int,
    offpeak_rate_cents: int,
    checkin_on: date,
    checkout_on: date,
    children: int,
    dogs: int,
) -> dict[str, int]:
    """Price a stay night by night at the seasonal rates, to the cent."""
    nights = nights_between(checkin_on, checkout_on)
    peak_nights = sum(1 for night in nights if season_for(night) == "peak")
    offpeak_nights = len(nights) - peak_nights
    accommodation = peak_nights * peak_rate_cents + offpeak_nights * offpeak_rate_cents
    child_cents = len(nights) * children * CHILD_NIGHT_CENTS
    dog_cents = len(nights) * dogs * DOG_NIGHT_CENTS
    price = accommodation + child_cents + dog_cents
    return {
        "nights": len(nights),
        "peak_nights": peak_nights,
        "offpeak_nights": offpeak_nights,
        "accommodation_cents": accommodation,
        "child_cents": child_cents,
        "dog_cents": dog_cents,
        "extras_cents": child_cents + dog_cents,
        "price_cents": price,
        # The deposit is a quarter of the price, rounded up so the
        # two parts always sum back to the price exactly.
        "deposit_cents": -(-price * DEPOSIT_PERCENT // 100),
        "damage_hold_cents": DAMAGE_HOLD_CENTS,
    }


def cancellation_refund_percent(notice_days: int) -> int:
    """Share of the price paid that a cancellation refunds."""
    for floor, percent in CANCELLATION_TIERS:
        if notice_days >= floor:
            return percent
    return 0


def rate_card() -> dict[str, Any]:
    """The standing extras and money rules, for display before booking."""
    return {
        "peak_season": "July, August and 20 December to 2 January",
        "child_night_cents": CHILD_NIGHT_CENTS,
        "child_night": format_money(CHILD_NIGHT_CENTS),
        "dog_night_cents": DOG_NIGHT_CENTS,
        "dog_night": format_money(DOG_NIGHT_CENTS),
        "max_dogs": MAX_DOGS,
        "deposit_percent": DEPOSIT_PERCENT,
        "deposit_due_days": DEPOSIT_DUE_DAYS,
        "balance_due_days_before_arrival": BALANCE_DUE_DAYS_BEFORE,
        "damage_hold_cents": DAMAGE_HOLD_CENTS,
        "damage_hold": format_money(DAMAGE_HOLD_CENTS),
        "damage_approval_threshold_cents": DAMAGE_APPROVAL_THRESHOLD_CENTS,
        "hold_days": HOLD_DAYS,
        "min_stay_nights": MIN_STAY_NIGHTS,
        "peak_weekend_min_nights": PEAK_WEEKEND_MIN_NIGHTS,
        "max_stay_nights": MAX_STAY_NIGHTS,
        "cancellation_tiers": [
            {"notice_days_at_least": floor, "refund_percent": percent}
            for floor, percent in CANCELLATION_TIERS
        ],
    }


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_coach(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "camping_coaches", ref, "camping coach")


def get_booking(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "camping_bookings", ref, "camping booking")


def get_turnaround(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "camping_turnarounds", ref, "turnaround")


def get_closure(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "camping_closures", ref, "coach closure")


def _parse_stored(text: Any) -> date:
    return date.fromisoformat(str(text))


def _derived_status(row: dict[str, Any], on: date) -> str:
    """Stored status, with hold expiry and overdue arrival derived."""
    status = str(row["status"])
    if status == "reserved" and row["reserved_until"]:
        if on > _parse_stored(row["reserved_until"]):
            return "hold_expired"
    if status == "confirmed" and on >= _parse_stored(row["checkout_on"]):
        return "arrival_overdue"
    return status


def _occupancy_end(row: dict[str, Any]) -> date:
    """First day the coach is free again after this booking.

    Normally the check-out day itself (half-open occupancy); an
    early departure frees the coach from the day the guest left.
    """
    if row["status"] == "checked_out" and row["checked_out_on"]:
        return min(
            _parse_stored(row["checked_out_on"]), _parse_stored(row["checkout_on"])
        )
    return _parse_stored(row["checkout_on"])


def _is_blocking(row: dict[str, Any], on: date) -> bool:
    """Whether a booking currently keeps other guests off its coach."""
    status = str(row["status"])
    if status == "reserved":
        return _derived_status(row, on) == "reserved"
    return status in ("confirmed", "checked_in", "checked_out")


def _blocking_bookings(
    store: Store, coach_id: int, on: date, *, exclude_id: int | None = None
) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT * FROM camping_bookings WHERE coach_id = ?"
        " AND status IN ('reserved', 'confirmed', 'checked_in',"
        " 'checked_out') ORDER BY checkin_on, id",
        (coach_id,),
    )
    return [row for row in rows if row["id"] != exclude_id and _is_blocking(row, on)]


def _overlaps(
    starts_on: date, ends_on: date, other_start: date, other_end: date
) -> bool:
    """Half-open overlap: touching intervals do not clash."""
    return starts_on < other_end and other_start < ends_on


def _clashing_booking(
    store: Store,
    coach_id: int,
    checkin_on: date,
    checkout_on: date,
    on: date,
    *,
    exclude_id: int | None = None,
) -> dict[str, Any] | None:
    for row in _blocking_bookings(store, coach_id, on, exclude_id=exclude_id):
        if _overlaps(
            checkin_on,
            checkout_on,
            _parse_stored(row["checkin_on"]),
            _occupancy_end(row),
        ):
            return row
    return None


def _clashing_closure(
    store: Store,
    coach_id: int,
    starts_on: date,
    ends_on: date,
    *,
    exclude_id: int | None = None,
) -> dict[str, Any] | None:
    for row in store.all(
        "SELECT * FROM camping_closures WHERE coach_id = ?"
        " AND status = 'active' ORDER BY starts_on, id",
        (coach_id,),
    ):
        if row["id"] == exclude_id:
            continue
        if _overlaps(
            starts_on,
            ends_on,
            _parse_stored(row["starts_on"]),
            _parse_stored(row["ends_on"]),
        ):
            return row
    return None


def _check_dates_free(
    store: Store,
    coach: dict[str, Any],
    checkin_on: date,
    checkout_on: date,
    on: date,
    *,
    exclude_id: int | None = None,
) -> None:
    """Refuse dates another guest or a closure already holds."""
    clash = _clashing_booking(
        store, int(coach["id"]), checkin_on, checkout_on, on, exclude_id=exclude_id
    )
    if clash is not None:
        raise ConflictError(
            f"{coach['code']} is already booked by {clash['code']}"
            f" ({clash['checkin_on']} to {_occupancy_end(clash).isoformat()})"
        )
    closure = _clashing_closure(store, int(coach["id"]), checkin_on, checkout_on)
    if closure is not None:
        raise ConflictError(
            f"{coach['code']} is out of service under {closure['code']}"
            f" ({closure['starts_on']} to {closure['ends_on']},"
            f" {closure['kind']})"
        )


def _coach_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    station = get_station(store, int(row["station_id"]))
    vehicle = None
    if row["vehicle_id"] is not None:
        vehicle = get_vehicle(store, int(row["vehicle_id"]))["number"]
    blocking = _blocking_bookings(store, int(row["id"]), on)
    current = [
        item
        for item in blocking
        if _parse_stored(item["checkin_on"]) <= on < _occupancy_end(item)
        and item["status"] in ("confirmed", "checked_in")
    ]
    held = [
        item
        for item in blocking
        if _parse_stored(item["checkin_on"]) <= on < _occupancy_end(item)
        and item["status"] == "reserved"
    ]
    closure = _clashing_closure(store, int(row["id"]), on, on + timedelta(days=1))
    if row["status"] == "retired":
        availability = "retired"
    elif closure is not None:
        availability = "closed"
    elif current:
        availability = "occupied"
    elif held:
        availability = "held"
    else:
        availability = "available"
    upcoming = [
        item
        for item in blocking
        if _occupancy_end(item) > on and item["status"] != "checked_out"
    ]
    pending = store.one(
        "SELECT COUNT(*) AS n FROM camping_turnarounds"
        " WHERE coach_id = ? AND status = 'pending'",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": station["code"],
        "station_name": station["name"],
        "vehicle": vehicle,
        "berths": row["berths"],
        "bedrooms": row["bedrooms"],
        "has_shower": bool(row["has_shower"]),
        "has_kitchen": bool(row["has_kitchen"]),
        "heating": row["heating"],
        "dogs_allowed": bool(row["dogs_allowed"]),
        "peak_rate_cents": row["peak_rate_cents"],
        "peak_rate": format_money(int(row["peak_rate_cents"])),
        "offpeak_rate_cents": row["offpeak_rate_cents"],
        "offpeak_rate": format_money(int(row["offpeak_rate_cents"])),
        "status": row["status"],
        "availability": availability,
        "current_booking": current[0]["code"] if current else None,
        "next_booking": upcoming[0]["code"] if upcoming else None,
        "next_checkin_on": upcoming[0]["checkin_on"] if upcoming else None,
        "pending_turnarounds": int(pending["n"]) if pending else 0,
        "notes": row["notes"],
    }


def add_coach(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    station_ref: Ref,
    berths: int,
    bedrooms: int,
    peak_rate_cents: int,
    offpeak_rate_cents: int,
    vehicle_ref: Ref | None = None,
    has_shower: bool = False,
    has_kitchen: bool = False,
    heating: str = "none",
    dogs_allowed: bool = False,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Register a converted carriage as a camping coach at a station."""
    actor = require_actor(actor)
    code = normalize_code(code, what="coach code")
    name = require_text(name, what="coach name", max_len=120)
    berths = require_int_range(berths, what="berths", low=1, high=12)
    bedrooms = require_int_range(bedrooms, what="bedrooms", low=1, high=6)
    if bedrooms > berths:
        raise ValidationError(
            f"a coach cannot have more bedrooms ({bedrooms})" f" than berths ({berths})"
        )
    peak_rate_cents = require_int_range(
        peak_rate_cents, what="peak nightly rate", low=1, high=1_000_000
    )
    offpeak_rate_cents = require_int_range(
        offpeak_rate_cents, what="off-peak nightly rate", low=1, high=1_000_000
    )
    if peak_rate_cents < offpeak_rate_cents:
        raise ValidationError("the peak nightly rate cannot be below the off-peak rate")
    require_choice(heating, HEATING_KINDS, "heating")
    on = on or date.today()
    with store.write():
        station = get_station(store, station_ref)
        vehicle_id: int | None = None
        if vehicle_ref is not None:
            vehicle = get_vehicle(store, vehicle_ref)
            if vehicle["kind"] != "carriage":
                raise ValidationError(
                    f"vehicle {vehicle['number']} is a {vehicle['kind']};"
                    " only a carriage converts to a camping coach"
                )
            clash = store.one(
                "SELECT code FROM camping_coaches WHERE vehicle_id = ?",
                (vehicle["id"],),
            )
            if clash:
                raise ConflictError(
                    f"carriage {vehicle['number']} is already camping"
                    f" coach {clash['code']}"
                )
            vehicle_id = int(vehicle["id"])
        if store.one("SELECT id FROM camping_coaches WHERE code = ?", (code,)):
            raise ConflictError(f"camping coach {code} already exists")
        coach_id = store.execute(
            "INSERT INTO camping_coaches (code, name, station_id,"
            " vehicle_id, berths, bedrooms, has_shower, has_kitchen,"
            " heating, dogs_allowed, peak_rate_cents,"
            " offpeak_rate_cents, status, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                station["id"],
                vehicle_id,
                berths,
                bedrooms,
                1 if has_shower else 0,
                1 if has_kitchen else 0,
                heating,
                1 if dogs_allowed else 0,
                peak_rate_cents,
                offpeak_rate_cents,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "camping.coach.add",
            "camping_coaches",
            coach_id,
            {"code": code, "station": station["code"], "berths": berths},
        )
        return _coach_view(store, get_coach(store, coach_id), on)


def set_coach_status(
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
        row = get_coach(store, ref)
        check_transition("camping coach", str(row["status"]), status, COACH_STATUSES)
        if status == "retired":
            blocking = [
                item
                for item in _blocking_bookings(store, int(row["id"]), on)
                if _occupancy_end(item) > on and item["status"] != "checked_out"
            ]
            if blocking:
                raise ConflictError(
                    f"{row['code']} still has booking"
                    f" {blocking[0]['code']} running to"
                    f" {_occupancy_end(blocking[0]).isoformat()};"
                    " it cannot retire yet"
                )
            pending = store.one(
                "SELECT code FROM camping_turnarounds"
                " WHERE coach_id = ? AND status = 'pending' ORDER BY id",
                (row["id"],),
            )
            if pending:
                raise ConflictError(
                    f"{row['code']} has turnaround {pending['code']}"
                    " still pending; finish or cancel it before retiring"
                )
        store.execute(
            "UPDATE camping_coaches SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "camping.coach.status",
            "camping_coaches",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _coach_view(store, get_coach(store, int(row["id"])), on)


def list_coaches(
    store: Store,
    *,
    status: str | None = None,
    station_ref: Ref | None = None,
    availability: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(COACH_STATUSES), "coach status")
    if availability is not None:
        require_choice(
            availability,
            ("available", "held", "occupied", "closed", "retired"),
            "availability",
        )
    on = on or date.today()
    station_id = get_station(store, station_ref)["id"] if station_ref else None
    views = [
        _coach_view(store, row, on)
        for row in store.all("SELECT * FROM camping_coaches ORDER BY code")
        if station_id is None or row["station_id"] == station_id
    ]
    return [
        view
        for view in views
        if (status is None or view["status"] == status)
        and (availability is None or view["availability"] == availability)
    ]


def show_coach(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_coach(store, ref)
    view = _coach_view(store, row, on)
    view["bookings"] = [
        _booking_view(store, item, on, detail=False)
        for item in store.all(
            "SELECT * FROM camping_bookings WHERE coach_id = ?"
            " ORDER BY checkin_on, id",
            (row["id"],),
        )
    ]
    view["closures"] = list_closures(store, coach_ref=int(row["id"]))
    view["turnarounds"] = list_turnarounds(store, coach_ref=int(row["id"]))
    return view


def _paid_cents(store: Store, booking_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS total"
        " FROM camping_payments WHERE booking_id = ?",
        (booking_id,),
    )
    return int(row["total"]) if row else 0


def _booking_money(
    store: Store, row: dict[str, Any], coach: dict[str, Any]
) -> dict[str, int]:
    """Quoted or frozen price, what is paid and what is still owed.

    Before confirmation the figures are a live quote from the
    coach's rates; from confirmation they are the frozen snapshot.
    Payments are taken to settle the price first and the damage
    hold second, which is how cancellation refunds are split.
    """
    if row["price_cents"] is not None:
        quote = quote_price(
            peak_rate_cents=int(row["peak_rate_cents"]),
            offpeak_rate_cents=int(row["offpeak_rate_cents"]),
            checkin_on=_parse_stored(row["checkin_on"]),
            checkout_on=_parse_stored(row["checkout_on"]),
            children=int(row["children"]),
            dogs=int(row["dogs"]),
        )
        # Recomputing from the frozen rates must reproduce the
        # frozen price; extras use the frozen per-night rates.
        nights = quote["nights"]
        child_cents = nights * int(row["children"]) * int(row["child_rate_cents"])
        dog_cents = nights * int(row["dogs"]) * int(row["dog_rate_cents"])
        quote["child_cents"] = child_cents
        quote["dog_cents"] = dog_cents
        quote["extras_cents"] = child_cents + dog_cents
        quote["price_cents"] = int(row["price_cents"])
        quote["accommodation_cents"] = int(row["price_cents"]) - child_cents - dog_cents
        quote["deposit_cents"] = int(row["deposit_cents"])
        quote["damage_hold_cents"] = int(row["damage_hold_cents"])
    else:
        quote = quote_price(
            peak_rate_cents=int(coach["peak_rate_cents"]),
            offpeak_rate_cents=int(coach["offpeak_rate_cents"]),
            checkin_on=_parse_stored(row["checkin_on"]),
            checkout_on=_parse_stored(row["checkout_on"]),
            children=int(row["children"]),
            dogs=int(row["dogs"]),
        )
    paid = _paid_cents(store, int(row["id"]))
    price = quote["price_cents"]
    hold = quote["damage_hold_cents"]
    damage = int(row["damage_cents"])
    extra_damage = max(0, damage - hold) if row["status"] == "checked_out" else 0
    total_due = price + hold + extra_damage
    owed = (
        max(0, total_due - paid)
        if row["status"]
        not in (
            "enquiry",
            "reserved",
            "cancelled",
            "no_show",
        )
        else 0
    )
    return {
        **quote,
        "total_due_cents": total_due,
        "paid_cents": paid,
        "paid_price_cents": min(paid, price),
        "paid_hold_cents": max(0, min(paid - price, hold)),
        "owed_cents": owed,
        "damage_cents": damage,
        "damage_refund_cents": (
            max(0, hold - damage) if row["status"] == "checked_out" else 0
        ),
        "extra_damage_cents": extra_damage,
    }


def _payment_status(row: dict[str, Any], money: dict[str, int]) -> str:
    status = str(row["status"])
    if status in ("enquiry", "reserved"):
        return "not_due"
    if status in ("cancelled", "no_show"):
        return "refunded" if int(row["refund_cents"]) else "nothing_paid"
    if money["owed_cents"] == 0:
        return "paid"
    if money["paid_cents"] == 0:
        return "unpaid"
    return "part_paid"


def _booking_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = True
) -> dict[str, Any]:
    coach = get_coach(store, int(row["coach_id"]))
    money = _booking_money(store, row, coach)
    derived = _derived_status(row, on)
    clash = None
    if row["status"] in ("enquiry", "reserved"):
        other = _clashing_booking(
            store,
            int(coach["id"]),
            _parse_stored(row["checkin_on"]),
            _parse_stored(row["checkout_on"]),
            on,
            exclude_id=int(row["id"]),
        )
        closure = _clashing_closure(
            store,
            int(coach["id"]),
            _parse_stored(row["checkin_on"]),
            _parse_stored(row["checkout_on"]),
        )
        if other is not None:
            clash = other["code"]
        elif closure is not None:
            clash = closure["code"]
    customer = None
    if row["customer_id"] is not None:
        customer = get_customer(store, int(row["customer_id"]))["code"]
    deposit_due_on = row["deposit_due_on"]
    balance_due_on = row["balance_due_on"]
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "coach": coach["code"],
        "coach_name": coach["name"],
        "guest_name": row["guest_name"],
        "guest_email": row["guest_email"],
        "customer": customer,
        "adults": row["adults"],
        "children": row["children"],
        "dogs": row["dogs"],
        "party_size": int(row["adults"]) + int(row["children"]),
        "checkin_on": row["checkin_on"],
        "checkout_on": row["checkout_on"],
        "nights": money["nights"],
        "peak_nights": money["peak_nights"],
        "offpeak_nights": money["offpeak_nights"],
        "status": row["status"],
        "derived_status": derived,
        "reserved_until": row["reserved_until"],
        "confirmed_on": row["confirmed_on"],
        "checked_in_on": row["checked_in_on"],
        "checked_out_on": row["checked_out_on"],
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"],
        "clash": clash,
        "price_frozen": row["price_cents"] is not None,
        "accommodation_cents": money["accommodation_cents"],
        "child_cents": money["child_cents"],
        "dog_cents": money["dog_cents"],
        "extras_cents": money["extras_cents"],
        "price_cents": money["price_cents"],
        "price": format_money(money["price_cents"]),
        "deposit_cents": money["deposit_cents"],
        "deposit": format_money(money["deposit_cents"]),
        "deposit_due_on": deposit_due_on,
        "deposit_overdue": bool(
            row["status"] == "confirmed"
            and deposit_due_on
            and on > _parse_stored(deposit_due_on)
            and money["paid_cents"] < money["deposit_cents"]
        ),
        "balance_due_on": balance_due_on,
        "balance_overdue": bool(
            row["status"] == "confirmed"
            and balance_due_on
            and on > _parse_stored(balance_due_on)
            and money["owed_cents"] > 0
        ),
        "damage_hold_cents": money["damage_hold_cents"],
        "total_due_cents": money["total_due_cents"],
        "paid_cents": money["paid_cents"],
        "owed_cents": money["owed_cents"],
        "owed": format_money(money["owed_cents"]),
        "payment_status": _payment_status(row, money),
        "refund_percent": row["refund_percent"],
        "refund_cents": row["refund_cents"],
        "refund": format_money(int(row["refund_cents"])),
        "damage_cents": money["damage_cents"],
        "damage_refund_cents": money["damage_refund_cents"],
        "extra_damage_cents": money["extra_damage_cents"],
        "condition_notes": row["condition_notes"],
        "damage_approved_by": row["damage_approved_by"],
        "notes": row["notes"],
    }
    if detail:
        view["payments"] = list_payments(store, booking_ref=int(row["id"]))
        turnaround = store.one(
            "SELECT * FROM camping_turnarounds WHERE after_booking_id = ?"
            " ORDER BY id DESC",
            (row["id"],),
        )
        view["turnaround"] = _turnaround_view(store, turnaround) if turnaround else None
    return view


def create_booking(
    store: Store,
    actor: str | None,
    *,
    coach_ref: Ref,
    guest_name: str,
    checkin_on: date,
    checkout_on: date,
    adults: int = 2,
    children: int = 0,
    dogs: int = 0,
    guest_email: str = "",
    customer_ref: Ref | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Open an enquiry: a priced quote that does not hold the dates."""
    actor = require_actor(actor)
    guest_name = require_text(guest_name, what="guest name", max_len=120)
    guest_email = guest_email.strip()
    if guest_email and not _EMAIL_RE.match(guest_email):
        raise ValidationError(f"invalid guest email: {guest_email!r}")
    adults = require_int_range(adults, what="adults", low=1, high=12)
    children = require_int_range(children, what="children", low=0, high=10)
    dogs = require_int_range(dogs, what="dogs", low=0, high=MAX_DOGS)
    on = on or date.today()
    if checkout_on <= checkin_on:
        raise ValidationError("check-out must be after check-in")
    if checkin_on < on:
        raise ValidationError(f"a stay cannot start in the past ({checkin_on} < {on})")
    nights = (checkout_on - checkin_on).days
    if nights > MAX_STAY_NIGHTS:
        raise ValidationError(
            f"a stay is at most {MAX_STAY_NIGHTS} nights, not {nights}"
        )
    minimum = minimum_stay(checkin_on, checkout_on)
    if nights < minimum:
        raise ValidationError(
            f"the minimum stay over {checkin_on} to {checkout_on}"
            f" is {minimum} nights, not {nights}"
        )
    with store.write():
        coach = get_coach(store, coach_ref)
        if coach["status"] != "active":
            raise ConflictError(f"camping coach {coach['code']} is retired")
        party = adults + children
        if party > int(coach["berths"]):
            raise ConflictError(
                f"a party of {party} does not fit {coach['code']}"
                f" ({coach['berths']} berths)"
            )
        if dogs and not coach["dogs_allowed"]:
            raise ConflictError(f"dogs are not allowed in {coach['code']}")
        customer_id: int | None = None
        if customer_ref is not None:
            customer_id = int(get_customer(store, customer_ref)["id"])
        code = next_code(store, "camping_bookings", "CBK")
        booking_id = store.execute(
            "INSERT INTO camping_bookings (code, coach_id, customer_id,"
            " guest_name, guest_email, adults, children, dogs,"
            " checkin_on, checkout_on, status, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'enquiry', ?, ?)",
            (
                code,
                coach["id"],
                customer_id,
                guest_name,
                guest_email,
                adults,
                children,
                dogs,
                checkin_on.isoformat(),
                checkout_on.isoformat(),
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "camping.booking.enquiry",
            "camping_bookings",
            booking_id,
            {
                "code": code,
                "coach": coach["code"],
                "checkin_on": checkin_on.isoformat(),
                "checkout_on": checkout_on.isoformat(),
            },
        )
        return _booking_view(store, get_booking(store, booking_id), on)


def reserve_booking(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Hold an enquiry's dates for seven days while the guest decides."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "camping booking", str(row["status"]), "reserved", BOOKING_STATUSES
        )
        coach = get_coach(store, int(row["coach_id"]))
        if coach["status"] != "active":
            raise ConflictError(f"camping coach {coach['code']} is retired")
        if on > _parse_stored(row["checkin_on"]):
            raise ConflictError(
                f"booking {row['code']} was to arrive on"
                f" {row['checkin_on']}; it can no longer be reserved"
            )
        _check_dates_free(
            store,
            coach,
            _parse_stored(row["checkin_on"]),
            _parse_stored(row["checkout_on"]),
            on,
            exclude_id=int(row["id"]),
        )
        reserved_until = min(
            on + timedelta(days=HOLD_DAYS), _parse_stored(row["checkin_on"])
        )
        store.execute(
            "UPDATE camping_bookings SET status = 'reserved',"
            " reserved_until = ? WHERE id = ?",
            (reserved_until.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "camping.booking.reserve",
            "camping_bookings",
            int(row["id"]),
            {"code": row["code"], "reserved_until": reserved_until.isoformat()},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def confirm_booking(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Confirm a booking, freezing its price and payment deadlines."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "camping booking", str(row["status"]), "confirmed", BOOKING_STATUSES
        )
        if row["status"] == "reserved" and _derived_status(row, on) == "hold_expired":
            raise ConflictError(
                f"the hold on {row['code']} expired on"
                f" {row['reserved_until']}; the dates are no longer held"
            )
        coach = get_coach(store, int(row["coach_id"]))
        if coach["status"] != "active":
            raise ConflictError(f"camping coach {coach['code']} is retired")
        checkin_on = _parse_stored(row["checkin_on"])
        if on > checkin_on:
            raise ConflictError(
                f"booking {row['code']} was to arrive on {row['checkin_on']};"
                " it can no longer be confirmed"
            )
        _check_dates_free(
            store,
            coach,
            checkin_on,
            _parse_stored(row["checkout_on"]),
            on,
            exclude_id=int(row["id"]),
        )
        quote = quote_price(
            peak_rate_cents=int(coach["peak_rate_cents"]),
            offpeak_rate_cents=int(coach["offpeak_rate_cents"]),
            checkin_on=checkin_on,
            checkout_on=_parse_stored(row["checkout_on"]),
            children=int(row["children"]),
            dogs=int(row["dogs"]),
        )
        deposit_due_on = min(on + timedelta(days=DEPOSIT_DUE_DAYS), checkin_on)
        balance_due_on = max(on, checkin_on - timedelta(days=BALANCE_DUE_DAYS_BEFORE))
        store.execute(
            "UPDATE camping_bookings SET status = 'confirmed',"
            " confirmed_on = ?, peak_rate_cents = ?,"
            " offpeak_rate_cents = ?, child_rate_cents = ?,"
            " dog_rate_cents = ?, price_cents = ?, deposit_cents = ?,"
            " damage_hold_cents = ?, deposit_due_on = ?,"
            " balance_due_on = ? WHERE id = ?",
            (
                on.isoformat(),
                coach["peak_rate_cents"],
                coach["offpeak_rate_cents"],
                CHILD_NIGHT_CENTS,
                DOG_NIGHT_CENTS,
                quote["price_cents"],
                quote["deposit_cents"],
                quote["damage_hold_cents"],
                deposit_due_on.isoformat(),
                balance_due_on.isoformat(),
                row["id"],
            ),
        )
        store.audit(
            actor,
            "camping.booking.confirm",
            "camping_bookings",
            int(row["id"]),
            {"code": row["code"], "price_cents": quote["price_cents"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def cancel_booking(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Cancel before arrival, refunding by the notice tier.

    The refund is the tiered share of the price actually paid plus
    the whole of any damage hold paid; it is recorded on the
    booking, not derived later, so the ledger stays honest.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "camping booking", str(row["status"]), "cancelled", BOOKING_STATUSES
        )
        checkin_on = _parse_stored(row["checkin_on"])
        if on > checkin_on:
            raise ConflictError(
                f"booking {row['code']} was to arrive on {row['checkin_on']};"
                " mark it no-show instead of cancelling"
            )
        coach = get_coach(store, int(row["coach_id"]))
        money = _booking_money(store, row, coach)
        notice_days = (checkin_on - on).days
        percent = (
            cancellation_refund_percent(notice_days)
            if row["status"] == "confirmed"
            else 100
        )
        refund = money["paid_price_cents"] * percent // 100 + money["paid_hold_cents"]
        store.execute(
            "UPDATE camping_bookings SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ?, refund_percent = ?,"
            " refund_cents = ? WHERE id = ?",
            (on.isoformat(), reason, percent, refund, row["id"]),
        )
        store.audit(
            actor,
            "camping.booking.cancel",
            "camping_bookings",
            int(row["id"]),
            {
                "code": row["code"],
                "reason": reason,
                "notice_days": notice_days,
                "refund_percent": percent,
                "refund_cents": refund,
            },
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def mark_no_show(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Mark a confirmed guest who never arrived; only the hold returns."""
    actor = require_actor(actor)
    reason = require_text(reason, what="no-show reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "camping booking", str(row["status"]), "no_show", BOOKING_STATUSES
        )
        if on < _parse_stored(row["checkin_on"]):
            raise ConflictError(
                f"booking {row['code']} is not due until {row['checkin_on']};"
                " it cannot be a no-show yet"
            )
        coach = get_coach(store, int(row["coach_id"]))
        money = _booking_money(store, row, coach)
        refund = money["paid_hold_cents"]
        store.execute(
            "UPDATE camping_bookings SET status = 'no_show',"
            " no_show_on = ?, cancel_reason = ?, refund_percent = 0,"
            " refund_cents = ? WHERE id = ?",
            (on.isoformat(), reason, refund, row["id"]),
        )
        store.audit(
            actor,
            "camping.booking.no_show",
            "camping_bookings",
            int(row["id"]),
            {"code": row["code"], "reason": reason, "refund_cents": refund},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def check_in(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Hand the coach over: bill settled and turnaround complete."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "camping booking", str(row["status"]), "checked_in", BOOKING_STATUSES
        )
        checkin_on = _parse_stored(row["checkin_on"])
        checkout_on = _parse_stored(row["checkout_on"])
        if on < checkin_on:
            raise ConflictError(
                f"booking {row['code']} arrives on {row['checkin_on']};"
                " the coach cannot be handed over early"
            )
        if on >= checkout_on:
            raise ConflictError(
                f"booking {row['code']} was to leave on {row['checkout_on']};"
                " there is no stay left to check in to"
            )
        coach = get_coach(store, int(row["coach_id"]))
        if coach["status"] != "active":
            raise ConflictError(f"camping coach {coach['code']} is retired")
        money = _booking_money(store, row, coach)
        if money["owed_cents"] > 0:
            raise ConflictError(
                f"booking {row['code']} still owes"
                f" {format_money(money['owed_cents'])} of"
                f" {format_money(money['total_due_cents'])};"
                " check-in needs the bill settled in full"
            )
        pending = store.one(
            "SELECT code, due_on FROM camping_turnarounds"
            " WHERE coach_id = ? AND status = 'pending' AND due_on <= ?"
            " ORDER BY due_on, id",
            (coach["id"], checkin_on.isoformat()),
        )
        if pending:
            raise ConflictError(
                f"turnaround {pending['code']} for {coach['code']}"
                f" (due {pending['due_on']}) is still pending;"
                " the coach is not ready for guests"
            )
        previous = store.one(
            "SELECT * FROM camping_bookings WHERE coach_id = ?"
            " AND status = 'checked_out' AND checked_out_on <= ?"
            " ORDER BY checked_out_on DESC, id DESC",
            (coach["id"], checkin_on.isoformat()),
        )
        if previous is not None:
            done = store.one(
                "SELECT id FROM camping_turnarounds WHERE coach_id = ?"
                " AND status = 'completed' AND completed_on >= ?"
                " AND completed_on <= ?",
                (coach["id"], previous["checked_out_on"], on.isoformat()),
            )
            if done is None:
                raise ConflictError(
                    f"{coach['code']} has had no completed turnaround"
                    f" since booking {previous['code']} left on"
                    f" {previous['checked_out_on']}"
                )
        store.execute(
            "UPDATE camping_bookings SET status = 'checked_in',"
            " checked_in_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "camping.booking.check_in",
            "camping_bookings",
            int(row["id"]),
            {"code": row["code"], "coach": coach["code"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def check_out(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    damage_cents: int = 0,
    condition_notes: str = "",
    approved_by: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Take the coach back, settle damage and raise the turnaround.

    Damage is charged against the hold; the remainder is the
    derived refund and any excess stays owed.  A charge above the
    approval threshold must name a second actor who approved it.
    """
    actor = require_actor(actor)
    damage_cents = require_int_range(
        damage_cents, what="damage charge", low=0, high=1_000_000
    )
    condition_notes = condition_notes.strip()[:300]
    if damage_cents and not condition_notes:
        raise ValidationError("a damage charge needs condition notes")
    approved_by = approved_by.strip()
    if damage_cents > DAMAGE_APPROVAL_THRESHOLD_CENTS:
        if not approved_by:
            raise ValidationError(
                f"a damage charge above"
                f" {format_money(DAMAGE_APPROVAL_THRESHOLD_CENTS)}"
                " needs --approved-by naming a second actor"
            )
        if approved_by == actor:
            raise ConflictError(
                "the actor recording a large damage charge cannot"
                " approve it themselves; a different actor must approve"
            )
    elif approved_by:
        raise ValidationError(
            "an approver is only recorded for a damage charge above"
            f" {format_money(DAMAGE_APPROVAL_THRESHOLD_CENTS)}"
        )
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "camping booking", str(row["status"]), "checked_out", BOOKING_STATUSES
        )
        if on <= _parse_stored(row["checkin_on"]):
            raise ConflictError(
                f"booking {row['code']} arrived on {row['checkin_on']};"
                " check-out cannot be on or before arrival day"
            )
        if on > _parse_stored(row["checkout_on"]):
            raise ConflictError(
                f"booking {row['code']} was to leave on {row['checkout_on']};"
                " check-out cannot be recorded after that day"
            )
        coach = get_coach(store, int(row["coach_id"]))
        store.execute(
            "UPDATE camping_bookings SET status = 'checked_out',"
            " checked_out_on = ?, damage_cents = ?,"
            " condition_notes = ?, damage_approved_by = ? WHERE id = ?",
            (on.isoformat(), damage_cents, condition_notes, approved_by, row["id"]),
        )
        turnaround_code = next_code(store, "camping_turnarounds", "CTA")
        turnaround_id = store.execute(
            "INSERT INTO camping_turnarounds (code, coach_id,"
            " after_booking_id, due_on, status, notes, created_at)"
            " VALUES (?, ?, ?, ?, 'pending', '', ?)",
            (turnaround_code, coach["id"], row["id"], on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "camping.booking.check_out",
            "camping_bookings",
            int(row["id"]),
            {
                "code": row["code"],
                "damage_cents": damage_cents,
                "approved_by": approved_by,
                "turnaround": turnaround_code,
            },
        )
        store.audit(
            actor,
            "camping.turnaround.create",
            "camping_turnarounds",
            turnaround_id,
            {"code": turnaround_code, "coach": coach["code"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])), on)


def list_bookings(
    store: Store,
    *,
    status: str | None = None,
    coach_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(
            status,
            (*BOOKING_STATUSES, "hold_expired", "arrival_overdue"),
            "booking status",
        )
    on = on or date.today()
    coach_id = get_coach(store, coach_ref)["id"] if coach_ref is not None else None
    views = [
        _booking_view(store, row, on, detail=False)
        for row in store.all("SELECT * FROM camping_bookings ORDER BY checkin_on, id")
        if coach_id is None or row["coach_id"] == coach_id
    ]
    return [
        view for view in views if status is None or view["derived_status"] == status
    ]


def show_booking(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _booking_view(store, get_booking(store, ref), on)


def record_payment(
    store: Store,
    actor: str | None,
    booking_ref: Ref,
    *,
    amount_cents: int,
    method: str = "bank_transfer",
    reference: str = "",
    paid_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Take money against a confirmed booking; never overpay it."""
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
        row = get_booking(store, booking_ref)
        if row["status"] in ("enquiry", "reserved"):
            raise ConflictError(
                f"booking {row['code']} is {row['status']};"
                " confirm it before taking payment"
            )
        if row["status"] in ("cancelled", "no_show"):
            raise ConflictError(
                f"booking {row['code']} is {row['status']};"
                " no further payment is due"
            )
        coach = get_coach(store, int(row["coach_id"]))
        money = _booking_money(store, row, coach)
        if amount_cents > money["owed_cents"]:
            raise ConflictError(
                f"payment of {format_money(amount_cents)} overpays"
                f" booking {row['code']}"
                f" ({format_money(money['owed_cents'])} owing)"
            )
        code = next_code(store, "camping_payments", "CPY")
        payment_id = store.execute(
            "INSERT INTO camping_payments (code, booking_id,"
            " amount_cents, paid_on, method, reference, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                amount_cents,
                paid_on.isoformat(),
                method,
                reference.strip()[:120],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "camping.payment.record",
            "camping_payments",
            payment_id,
            {"code": code, "booking": row["code"], "amount_cents": amount_cents},
        )
        view = _booking_view(store, get_booking(store, int(row["id"])), on)
        view["payment"] = code
        return view


def _payment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    booking = get_booking(store, int(row["booking_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "booking": booking["code"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "paid_on": row["paid_on"],
        "method": row["method"],
        "reference": row["reference"],
    }


def list_payments(
    store: Store, *, booking_ref: Ref | None = None
) -> list[dict[str, Any]]:
    booking_id = (
        get_booking(store, booking_ref)["id"] if booking_ref is not None else None
    )
    return [
        _payment_view(store, row)
        for row in store.all("SELECT * FROM camping_payments ORDER BY paid_on, id")
        if booking_id is None or row["booking_id"] == booking_id
    ]


def _closure_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    coach = get_coach(store, int(row["coach_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "coach": coach["code"],
        "kind": row["kind"],
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "nights": (
            _parse_stored(row["ends_on"]) - _parse_stored(row["starts_on"])
        ).days,
        "reason": row["reason"],
        "status": row["status"],
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"],
    }


def add_closure(
    store: Store,
    actor: str | None,
    *,
    coach_ref: Ref,
    kind: str,
    starts_on: date,
    ends_on: date,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Take a coach out of service over [starts_on, ends_on).

    ``ends_on`` is the first day the coach can be let again, the
    same half-open convention as a stay.  A closure may not overlap
    a booking that holds the dates, nor another live closure.
    """
    actor = require_actor(actor)
    require_choice(kind, CLOSURE_KINDS, "closure kind")
    reason = require_text(reason, what="closure reason", max_len=300)
    on = on or date.today()
    if ends_on <= starts_on:
        raise ValidationError("a closure must end after it starts")
    if ends_on <= on:
        raise ValidationError("a closure cannot lie wholly in the past")
    with store.write():
        coach = get_coach(store, coach_ref)
        clash = _clashing_booking(store, int(coach["id"]), starts_on, ends_on, on)
        if clash is not None:
            raise ConflictError(
                f"{coach['code']} is booked by {clash['code']}"
                f" ({clash['checkin_on']} to"
                f" {_occupancy_end(clash).isoformat()}); the closure"
                " cannot overlap a held booking"
            )
        other = _clashing_closure(store, int(coach["id"]), starts_on, ends_on)
        if other is not None:
            raise ConflictError(
                f"{coach['code']} is already closed under {other['code']}"
                f" ({other['starts_on']} to {other['ends_on']})"
            )
        code = next_code(store, "camping_closures", "CCL")
        closure_id = store.execute(
            "INSERT INTO camping_closures (code, coach_id, kind,"
            " starts_on, ends_on, reason, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                coach["id"],
                kind,
                starts_on.isoformat(),
                ends_on.isoformat(),
                reason,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "camping.closure.add",
            "camping_closures",
            closure_id,
            {"code": code, "coach": coach["code"], "kind": kind},
        )
        return _closure_view(store, get_closure(store, closure_id))


def cancel_closure(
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
        row = get_closure(store, ref)
        check_transition(
            "coach closure", str(row["status"]), "cancelled", CLOSURE_STATUSES
        )
        store.execute(
            "UPDATE camping_closures SET status = 'cancelled',"
            " cancelled_on = ?, cancel_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "camping.closure.cancel",
            "camping_closures",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _closure_view(store, get_closure(store, int(row["id"])))


def list_closures(
    store: Store,
    *,
    coach_ref: Ref | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(CLOSURE_STATUSES), "closure status")
    coach_id = get_coach(store, coach_ref)["id"] if coach_ref is not None else None
    return [
        _closure_view(store, row)
        for row in store.all("SELECT * FROM camping_closures ORDER BY starts_on, id")
        if (coach_id is None or row["coach_id"] == coach_id)
        and (status is None or row["status"] == status)
    ]


def _turnaround_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    coach = get_coach(store, int(row["coach_id"]))
    after = None
    if row["after_booking_id"] is not None:
        after = get_booking(store, int(row["after_booking_id"]))["code"]
    tasks = {task: bool(row[column]) for task, column in _TASK_COLUMNS.items()}
    return {
        "id": row["id"],
        "code": row["code"],
        "coach": coach["code"],
        "after_booking": after,
        "due_on": row["due_on"],
        "status": row["status"],
        "tasks": tasks,
        "tasks_done": sum(1 for done in tasks.values() if done),
        "tasks_outstanding": [task for task, done in tasks.items() if not done],
        "completed_on": row["completed_on"],
        "completed_by": row["completed_by"],
        "cancel_reason": row["cancel_reason"],
        "notes": row["notes"],
    }


def add_turnaround(
    store: Store,
    actor: str | None,
    *,
    coach_ref: Ref,
    due_on: date,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Schedule a manual turnaround (a deep clean, a pre-season prep).

    The due date may be a changeover day -- one guest's departure
    and the next arrival -- but may not fall strictly inside a held
    stay, when guests are in residence.
    """
    actor = require_actor(actor)
    on = on or date.today()
    if due_on < on:
        raise ValidationError("a turnaround cannot be due in the past")
    with store.write():
        coach = get_coach(store, coach_ref)
        for row in _blocking_bookings(store, int(coach["id"]), on):
            if _parse_stored(row["checkin_on"]) < due_on < _occupancy_end(row):
                raise ConflictError(
                    f"{coach['code']} has guests in residence under"
                    f" {row['code']} on {due_on}; a turnaround cannot"
                    " fall inside a stay"
                )
        duplicate = store.one(
            "SELECT code FROM camping_turnarounds WHERE coach_id = ?"
            " AND status = 'pending' AND due_on = ? ORDER BY id",
            (coach["id"], due_on.isoformat()),
        )
        if duplicate:
            raise ConflictError(
                f"turnaround {duplicate['code']} is already pending"
                f" for {coach['code']} on {due_on}"
            )
        code = next_code(store, "camping_turnarounds", "CTA")
        turnaround_id = store.execute(
            "INSERT INTO camping_turnarounds (code, coach_id,"
            " after_booking_id, due_on, status, notes, created_at)"
            " VALUES (?, ?, NULL, ?, 'pending', ?, ?)",
            (code, coach["id"], due_on.isoformat(), notes.strip()[:300], now_iso()),
        )
        store.audit(
            actor,
            "camping.turnaround.create",
            "camping_turnarounds",
            turnaround_id,
            {"code": code, "coach": coach["code"], "due_on": due_on.isoformat()},
        )
        return _turnaround_view(store, get_turnaround(store, turnaround_id))


def record_turnaround_task(
    store: Store,
    actor: str | None,
    ref: Ref,
    task: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Tick one turnaround task off as it is done."""
    actor = require_actor(actor)
    require_choice(task, TURNAROUND_TASKS, "turnaround task")
    on = on or date.today()
    with store.write():
        row = get_turnaround(store, ref)
        if row["status"] != "pending":
            raise TransitionError(
                f"turnaround {row['code']} is {row['status']};"
                " its tasks can no longer be recorded"
            )
        column = _TASK_COLUMNS[task]
        if row[column]:
            raise ConflictError(
                f"the {task} task on turnaround {row['code']}"
                " is already recorded done"
            )
        store.execute(
            f"UPDATE camping_turnarounds SET {column} = 1 WHERE id = ?",  # noqa: S608
            (row["id"],),
        )
        store.audit(
            actor,
            "camping.turnaround.task",
            "camping_turnarounds",
            int(row["id"]),
            {"code": row["code"], "task": task},
        )
        return _turnaround_view(store, get_turnaround(store, int(row["id"])))


def complete_turnaround(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Sign a turnaround off once every task is recorded done."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_turnaround(store, ref)
        check_transition(
            "turnaround", str(row["status"]), "completed", TURNAROUND_STATUSES
        )
        outstanding = [
            task for task, column in _TASK_COLUMNS.items() if not row[column]
        ]
        if outstanding:
            raise ConflictError(
                f"turnaround {row['code']} still has"
                f" {', '.join(outstanding)} outstanding;"
                " it cannot be signed off yet"
            )
        store.execute(
            "UPDATE camping_turnarounds SET status = 'completed',"
            " completed_on = ?, completed_by = ? WHERE id = ?",
            (on.isoformat(), actor, row["id"]),
        )
        store.audit(
            actor,
            "camping.turnaround.complete",
            "camping_turnarounds",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _turnaround_view(store, get_turnaround(store, int(row["id"])))


def cancel_turnaround(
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
        row = get_turnaround(store, ref)
        check_transition(
            "turnaround", str(row["status"]), "cancelled", TURNAROUND_STATUSES
        )
        store.execute(
            "UPDATE camping_turnarounds SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "camping.turnaround.cancel",
            "camping_turnarounds",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _turnaround_view(store, get_turnaround(store, int(row["id"])))


def list_turnarounds(
    store: Store,
    *,
    coach_ref: Ref | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(TURNAROUND_STATUSES), "turnaround status")
    coach_id = get_coach(store, coach_ref)["id"] if coach_ref is not None else None
    return [
        _turnaround_view(store, row)
        for row in store.all("SELECT * FROM camping_turnarounds ORDER BY due_on, id")
        if (coach_id is None or row["coach_id"] == coach_id)
        and (status is None or row["status"] == status)
    ]


def due_list(
    store: Store, *, on: date | None = None, within_days: int = 14
) -> dict[str, Any]:
    """Money overdue, today's movements and work waiting to be done."""
    on = on or date.today()
    within_days = require_int_range(within_days, what="within_days", low=0, high=3650)
    horizon = on + timedelta(days=within_days)
    bookings = list_bookings(store, on=on)
    deposits_overdue = [
        {
            "booking": item["code"],
            "coach": item["coach"],
            "guest_name": item["guest_name"],
            "checkin_on": item["checkin_on"],
            "deposit_due_on": item["deposit_due_on"],
            "deposit_cents": item["deposit_cents"],
            "paid_cents": item["paid_cents"],
            "shortfall_cents": int(item["deposit_cents"]) - int(item["paid_cents"]),
        }
        for item in bookings
        if item["deposit_overdue"]
    ]
    balances_due = [
        {
            "booking": item["code"],
            "coach": item["coach"],
            "guest_name": item["guest_name"],
            "checkin_on": item["checkin_on"],
            "balance_due_on": item["balance_due_on"],
            "owed_cents": item["owed_cents"],
            "overdue": item["balance_overdue"],
        }
        for item in bookings
        if item["status"] == "confirmed"
        and int(item["owed_cents"]) > 0
        and item["balance_due_on"]
        and _parse_stored(item["balance_due_on"]) <= horizon
    ]
    arrivals_today = [
        {
            "booking": item["code"],
            "coach": item["coach"],
            "guest_name": item["guest_name"],
            "party_size": item["party_size"],
            "checkout_on": item["checkout_on"],
            "owed_cents": item["owed_cents"],
        }
        for item in bookings
        if item["status"] == "confirmed" and item["checkin_on"] == on.isoformat()
    ]
    departures_today = [
        {
            "booking": item["code"],
            "coach": item["coach"],
            "guest_name": item["guest_name"],
            "checkin_on": item["checkin_on"],
        }
        for item in bookings
        if item["status"] == "checked_in" and item["checkout_on"] == on.isoformat()
    ]
    holds_expiring = [
        {
            "booking": item["code"],
            "coach": item["coach"],
            "guest_name": item["guest_name"],
            "checkin_on": item["checkin_on"],
            "reserved_until": item["reserved_until"],
        }
        for item in bookings
        if item["derived_status"] == "reserved"
        and item["reserved_until"]
        and _parse_stored(item["reserved_until"]) <= horizon
    ]
    turnarounds_pending = [
        {
            "turnaround": item["code"],
            "coach": item["coach"],
            "due_on": item["due_on"],
            "tasks_outstanding": item["tasks_outstanding"],
            "overdue": _parse_stored(item["due_on"]) < on,
        }
        for item in list_turnarounds(store, status="pending")
        if _parse_stored(item["due_on"]) <= horizon
    ]
    closures_current = [
        {
            "closure": item["code"],
            "coach": item["coach"],
            "kind": item["kind"],
            "starts_on": item["starts_on"],
            "ends_on": item["ends_on"],
        }
        for item in list_closures(store, status="active")
        if _parse_stored(item["starts_on"]) <= horizon
        and _parse_stored(item["ends_on"]) > on
    ]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "deposits_overdue": deposits_overdue,
        "balances_due": balances_due,
        "arrivals_today": arrivals_today,
        "departures_today": departures_today,
        "holds_expiring": holds_expiring,
        "turnarounds_pending": turnarounds_pending,
        "closures_current": closures_current,
        "count": (
            len(deposits_overdue)
            + len(balances_due)
            + len(arrivals_today)
            + len(departures_today)
            + len(holds_expiring)
            + len(turnarounds_pending)
            + len(closures_current)
        ),
    }


def _night_revenue_cents(row: dict[str, Any], night: date) -> int:
    """One night's share of a frozen price, extras included."""
    rate = (
        int(row["peak_rate_cents"])
        if season_for(night) == "peak"
        else int(row["offpeak_rate_cents"])
    )
    return (
        rate
        + int(row["children"]) * int(row["child_rate_cents"])
        + int(row["dogs"]) * int(row["dog_rate_cents"])
    )


def report(
    store: Store, *, on: date | None = None, year: int | None = None
) -> dict[str, Any]:
    """Occupancy and revenue by coach and by month for one year.

    Revenue is recognised night by night from the frozen rates of
    confirmed, in-residence, departed and no-show bookings, so a
    stay across a month boundary splits exactly; occupancy counts
    the nights actually held, and a month's available nights are
    its days less any closure nights in it.
    """
    on = on or date.today()
    year = require_int_range(
        year if year is not None else on.year, what="year", low=2000, high=2100
    )
    coaches = store.all("SELECT * FROM camping_coaches ORDER BY code")
    recognised = store.all(
        "SELECT * FROM camping_bookings WHERE status IN"
        " ('confirmed', 'checked_in', 'checked_out', 'no_show')"
        " ORDER BY checkin_on, id"
    )
    coach_months: list[dict[str, Any]] = []
    months: dict[int, dict[str, int]] = {
        month: {"nights_booked": 0, "nights_available": 0, "revenue_cents": 0}
        for month in range(1, 13)
    }
    coach_totals: list[dict[str, Any]] = []
    for coach in coaches:
        closures = [
            row
            for row in store.all(
                "SELECT * FROM camping_closures WHERE coach_id = ?"
                " AND status = 'active'",
                (coach["id"],),
            )
        ]
        mine = [row for row in recognised if row["coach_id"] == coach["id"]]
        total_nights = 0
        total_available = 0
        total_revenue = 0
        for month in range(1, 13):
            days = calendar.monthrange(year, month)[1]
            first = date(year, month, 1)
            following = first + timedelta(days=days)
            closed_nights = 0
            for closure in closures:
                start = max(first, _parse_stored(closure["starts_on"]))
                end = min(following, _parse_stored(closure["ends_on"]))
                closed_nights += max(0, (end - start).days)
            available = days - closed_nights
            booked = 0
            revenue = 0
            for row in mine:
                for night in nights_between(
                    _parse_stored(row["checkin_on"]),
                    _occupancy_end(row)
                    if row["status"] == "checked_out"
                    else _parse_stored(row["checkout_on"]),
                ):
                    if night.year == year and night.month == month:
                        booked += 1
                        revenue += _night_revenue_cents(row, night)
            coach_months.append(
                {
                    "coach": coach["code"],
                    "month": f"{year}-{month:02d}",
                    "nights_booked": booked,
                    "nights_available": available,
                    "occupancy_percent": (
                        round(100.0 * booked / available, 1) if available else 0.0
                    ),
                    "revenue_cents": revenue,
                    "revenue": format_money(revenue),
                }
            )
            months[month]["nights_booked"] += booked
            months[month]["nights_available"] += available
            months[month]["revenue_cents"] += revenue
            total_nights += booked
            total_available += available
            total_revenue += revenue
        coach_bookings = [
            _booking_view(store, row, on, detail=False)
            for row in store.all(
                "SELECT * FROM camping_bookings WHERE coach_id = ? ORDER BY id",
                (coach["id"],),
            )
        ]
        coach_totals.append(
            {
                "coach": coach["code"],
                "name": coach["name"],
                "status": coach["status"],
                "bookings": len(coach_bookings),
                "nights_booked": total_nights,
                "nights_available": total_available,
                "occupancy_percent": (
                    round(100.0 * total_nights / total_available, 1)
                    if total_available
                    else 0.0
                ),
                "revenue_cents": total_revenue,
                "revenue": format_money(total_revenue),
                "collected_cents": sum(
                    int(item["paid_cents"]) for item in coach_bookings
                ),
                "refunded_cents": sum(
                    int(item["refund_cents"]) for item in coach_bookings
                ),
                "damage_cents": sum(
                    int(item["damage_cents"]) for item in coach_bookings
                ),
            }
        )
    bookings = list_bookings(store, on=on)
    by_status: dict[str, int] = {}
    for item in bookings:
        key = str(item["derived_status"])
        by_status[key] = by_status.get(key, 0) + 1
    month_rows: list[dict[str, Any]] = [
        {
            "month": f"{year}-{month:02d}",
            "nights_booked": values["nights_booked"],
            "nights_available": values["nights_available"],
            "occupancy_percent": (
                round(100.0 * values["nights_booked"] / values["nights_available"], 1)
                if values["nights_available"]
                else 0.0
            ),
            "revenue_cents": values["revenue_cents"],
            "revenue": format_money(values["revenue_cents"]),
        }
        for month, values in months.items()
    ]
    return {
        "on": on.isoformat(),
        "year": year,
        "coaches": len(coaches),
        "bookings": len(bookings),
        "bookings_by_status": by_status,
        "revenue_cents": sum(int(row["revenue_cents"]) for row in month_rows),
        "revenue": format_money(sum(int(row["revenue_cents"]) for row in month_rows)),
        "collected_cents": sum(int(item["collected_cents"]) for item in coach_totals),
        "refunded_cents": sum(int(item["refunded_cents"]) for item in coach_totals),
        "damage_cents": sum(int(item["damage_cents"]) for item in coach_totals),
        "owed_cents": sum(int(item["owed_cents"]) for item in bookings),
        "by_coach": coach_totals,
        "by_month": month_rows,
        "coach_months": coach_months,
    }
