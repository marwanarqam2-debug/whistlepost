"""Education visits: school parties, their ratios, fees and timetables.

A programme is what the railway offers a school -- a band (early
years through adult learning), a home station, how many pupils it
can take, how long it lasts, what a pupil pays, and whether the
party rides the train.  A visit is one school booked onto one
programme on one day.  The adult ratio is derived from the band,
never asserted: early years need an adult per four pupils, primary
one per eight, and so on.  Adults up to that required number travel
free; every extra adult pays the programme's extra-adult charge.

A visit moves enquiry -> provisional -> confirmed -> completed,
with cancelled and no_show as the unhappy exits.  Confirmation is
gated on derived readiness, not on someone's say-so: the party fits
the programme capacity, enough adults are coming for the band, the
risk assessment has been sent and acknowledged, a safeguarding
lead is named, the deposit (a quarter of the fee, rounded up) is
paid or formally waived with a reason, and a programme that rides
the train has a train-ride session in the day's timetable.

Money stays on the visit -- no invoice lines.  Payments are a small
ledger (deposit, balance, refund) that can never overpay the fee.
Cancellation keeps a share of the fee by notice: nothing beyond
28 days, the deposit inside 28, half inside a week, everything on
the day or for a no-show.  What is kept is frozen on the visit when
it cancels, so a later price change cannot rewrite history; any
payment above the kept share is shown as refund due.

Sessions timetable the day -- arrival, station tour, train ride,
workshop, lunch, talk.  They may not overlap each other, their
whole span must fit the programme's duration window, a lunch room
must seat the whole party, and a facilitator cannot lead two
overlapping sessions on the same date, whichever visits they belong
to.  Feedback closes the loop after completion: one teacher rating
per visit, feeding the report's pupils-reached and rating figures.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import get_customer
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import (
    format_money,
    format_time,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int
BANDS = ("early_years", "primary", "secondary", "post16", "adult_learning")
# Pupils one accompanying adult may supervise, by band.
PUPILS_PER_ADULT = {
    "early_years": 4,
    "primary": 8,
    "secondary": 12,
    "post16": 15,
    "adult_learning": 20,
}
PROGRAMME_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
VISIT_STATUSES: dict[str, tuple[str, ...]] = {
    "enquiry": ("provisional", "cancelled"),
    "provisional": ("enquiry", "confirmed", "cancelled"),
    "confirmed": ("completed", "cancelled", "no_show"),
    "completed": (),
    "cancelled": (),
    "no_show": (),
}
OPEN_STATUSES = ("enquiry", "provisional", "confirmed")
SESSION_KINDS = ("arrival", "station_tour", "train_ride", "workshop", "lunch", "talk")
PAYMENT_KINDS = ("deposit", "balance", "refund")
PAYMENT_METHODS = ("cash", "card", "bank", "cheque")
DEPOSIT_PERCENT = 25
FULL_REFUND_DAYS = 28
HALF_FEE_DAYS = 7
DUE_WINDOW_DAYS = 14


def required_adults(band: str, pupils: int) -> int:
    """Adults the band's ratio demands for this many pupils."""
    ratio = PUPILS_PER_ADULT[band]
    return max(1, -(-pupils // ratio))


def deposit_due_cents(fee_cents: int) -> int:
    """A quarter of the fee, rounded up so the deposit is never short."""
    return -(-fee_cents * DEPOSIT_PERCENT // 100)


def cancellation_retained_cents(fee_cents: int, days_before: int) -> int:
    """Share of the fee kept when a visit cancels at this notice."""
    if days_before > FULL_REFUND_DAYS:
        return 0
    if days_before > HALF_FEE_DAYS:
        return deposit_due_cents(fee_cents)
    if days_before >= 1:
        return -(-fee_cents // 2)
    return fee_cents


def get_programme(store: Store, ref: Ref) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "education_programmes",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such education programme: {ref!r}")
    return row


def get_visit(store: Store, ref: Ref) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "education_visits", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such education visit: {ref!r}")
    return row


def _fee_parts(programme: dict[str, Any], pupils: int, adults: int) -> dict[str, int]:
    needed = required_adults(str(programme["band"]), pupils)
    extra = max(0, adults - needed)
    pupil_fee = pupils * int(programme["price_per_pupil_cents"])
    adult_fee = extra * int(programme["extra_adult_cents"])
    return {
        "required_adults": needed,
        "free_adults": min(adults, needed),
        "extra_adults": extra,
        "pupil_fee_cents": pupil_fee,
        "extra_adult_fee_cents": adult_fee,
        "fee_cents": pupil_fee + adult_fee,
    }


def _paid_cents(store: Store, visit_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'refund' THEN -amount_cents"
        " ELSE amount_cents END), 0) AS paid FROM education_payments"
        " WHERE visit_id = ?",
        (visit_id,),
    )
    return int(row["paid"]) if row else 0


def _sessions(store: Store, visit_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT s.*, p.code AS facilitator_code, st.code AS station_code"
        " FROM education_sessions s"
        " LEFT JOIN people p ON p.id = s.facilitator_id"
        " LEFT JOIN stations st ON st.id = s.station_id"
        " WHERE s.visit_id = ? ORDER BY s.start_min, s.id",
        (visit_id,),
    )


def _session_view(row: dict[str, Any]) -> dict[str, Any]:
    start = int(row["start_min"])
    duration = int(row["duration_minutes"])
    return {
        "code": row["code"],
        "kind": row["kind"],
        "title": row["title"],
        "start": format_time(start),
        "start_min": start,
        "duration_minutes": duration,
        "ends": format_time(start + duration),
        "station": row["station_code"],
        "facilitator": row["facilitator_code"],
        "room_name": row["room_name"],
        "room_capacity": row["room_capacity"],
        "status": row["status"],
    }


def _readiness(
    store: Store,
    programme: dict[str, Any],
    visit: dict[str, Any],
    fee: dict[str, int],
    paid: int,
    on: date,
) -> list[str]:
    """Why this visit cannot be confirmed yet; empty means ready."""
    reasons: list[str] = []
    if programme["status"] != "active":
        reasons.append(f"programme {programme['code']} is retired")
    if str(visit["visit_on"]) < on.isoformat():
        reasons.append(f"visit date {visit['visit_on']} has passed")
    if int(visit["pupils"]) > int(programme["capacity_pupils"]):
        reasons.append(
            f"{visit['pupils']} pupils over the programme capacity"
            f" of {programme['capacity_pupils']}"
        )
    if int(visit["adults"]) < fee["required_adults"]:
        reasons.append(
            f"{visit['adults']} adults for {visit['pupils']}"
            f" {programme['band']} pupils; the ratio needs"
            f" {fee['required_adults']}"
        )
    if visit["risk_sent_on"] is None:
        reasons.append("risk assessment not sent")
    elif visit["risk_ack_on"] is None:
        reasons.append("risk assessment sent but not acknowledged")
    if visit["safeguarding_lead_id"] is None:
        reasons.append("no safeguarding lead named")
    due = deposit_due_cents(fee["fee_cents"])
    if not visit["deposit_waived"] and paid < due:
        reasons.append(f"deposit {format_money(due)} due, {format_money(paid)} paid")
    if programme["requires_train"]:
        rides = [
            s
            for s in _sessions(store, int(visit["id"]))
            if s["kind"] == "train_ride" and s["status"] == "active"
        ]
        if not rides:
            reasons.append("programme rides the train but no train_ride session")
    return reasons


def _programme_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    counts = store.one(
        "SELECT COUNT(*) AS visits,"
        " COALESCE(SUM(CASE WHEN status = 'completed' THEN pupils END), 0)"
        " AS pupils_reached FROM education_visits WHERE programme_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "band": row["band"],
        "pupils_per_adult": PUPILS_PER_ADULT[str(row["band"])],
        "capacity_pupils": row["capacity_pupils"],
        "duration_minutes": row["duration_minutes"],
        "price_per_pupil_cents": row["price_per_pupil_cents"],
        "price_per_pupil": format_money(int(row["price_per_pupil_cents"])),
        "extra_adult_cents": row["extra_adult_cents"],
        "extra_adult": format_money(int(row["extra_adult_cents"])),
        "station": get_station(store, int(row["station_id"]))["code"],
        "requires_train": bool(row["requires_train"]),
        "status": row["status"],
        "visits": int(counts["visits"]) if counts else 0,
        "pupils_reached": int(counts["pupils_reached"]) if counts else 0,
    }


def _visit_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    programme = get_programme(store, int(row["programme_id"]))
    fee = _fee_parts(programme, int(row["pupils"]), int(row["adults"]))
    paid = _paid_cents(store, int(row["id"]))
    retained = row["retained_cents"]
    charge = int(retained) if retained is not None else fee["fee_cents"]
    lead = None
    if row["safeguarding_lead_id"] is not None:
        lead = get_person(store, int(row["safeguarding_lead_id"]))["code"]
    customer = None
    if row["customer_id"] is not None:
        customer = get_customer(store, int(row["customer_id"]))["code"]
    sessions = _sessions(store, int(row["id"]))
    reasons = (
        _readiness(store, programme, row, fee, paid, on)
        if row["status"] in ("enquiry", "provisional")
        else []
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "programme": programme["code"],
        "band": programme["band"],
        "school_name": row["school_name"],
        "customer": customer,
        "visit_on": row["visit_on"],
        "pupils": row["pupils"],
        "adults": row["adults"],
        "party_size": int(row["pupils"]) + int(row["adults"]),
        "lead_teacher": row["lead_teacher"],
        "safeguarding_lead": lead,
        "risk_sent_on": row["risk_sent_on"],
        "risk_ack_on": row["risk_ack_on"],
        "status": row["status"],
        "required_adults": fee["required_adults"],
        "free_adults": fee["free_adults"],
        "extra_adults": fee["extra_adults"],
        "ratio_ok": int(row["adults"]) >= fee["required_adults"],
        "pupil_fee_cents": fee["pupil_fee_cents"],
        "extra_adult_fee_cents": fee["extra_adult_fee_cents"],
        "fee_cents": fee["fee_cents"],
        "fee": format_money(fee["fee_cents"]),
        "deposit_due_cents": deposit_due_cents(fee["fee_cents"]),
        "deposit_waived": bool(row["deposit_waived"]),
        "waiver_reason": row["waiver_reason"],
        "paid_cents": paid,
        "charge_cents": charge,
        "balance_cents": max(0, charge - paid),
        "refund_due_cents": max(0, paid - charge) if retained is not None else 0,
        "retained_cents": retained,
        "cancelled_on": row["cancelled_on"],
        "cancel_reason": row["cancel_reason"],
        "sessions": len([s for s in sessions if s["status"] == "active"]),
        "ready_to_confirm": not reasons,
        "readiness_reasons": reasons,
    }


def add_programme(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    band: str,
    capacity_pupils: int,
    duration_minutes: int,
    price_per_pupil_cents: int,
    station_ref: Ref,
    extra_adult_cents: int = 500,
    requires_train: bool = False,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="programme code")
    name = require_text(name, what="programme name", max_len=120)
    require_choice(band, BANDS, "band")
    capacity_pupils = require_int_range(
        capacity_pupils, what="capacity_pupils", low=1, high=500
    )
    duration_minutes = require_int_range(
        duration_minutes, what="duration_minutes", low=30, high=600
    )
    price_per_pupil_cents = require_int_range(
        price_per_pupil_cents, what="price_per_pupil_cents", low=0, high=100_000
    )
    extra_adult_cents = require_int_range(
        extra_adult_cents, what="extra_adult_cents", low=0, high=100_000
    )
    with store.write():
        station_id = int(get_station(store, station_ref)["id"])
        if store.one("SELECT id FROM education_programmes WHERE code = ?", (code,)):
            raise ConflictError(f"education programme {code} already exists")
        programme_id = store.execute(
            "INSERT INTO education_programmes (code, name, band,"
            " capacity_pupils, duration_minutes, price_per_pupil_cents,"
            " extra_adult_cents, station_id, requires_train, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                name,
                band,
                capacity_pupils,
                duration_minutes,
                price_per_pupil_cents,
                extra_adult_cents,
                station_id,
                1 if requires_train else 0,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "education.programme.add",
            "education_programmes",
            programme_id,
            {"code": code, "band": band},
        )
        return _programme_view(store, get_programme(store, programme_id))


def set_programme_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="status reason", max_len=300)
    with store.write():
        row = get_programme(store, ref)
        check_transition(
            "education programme", str(row["status"]), status, PROGRAMME_STATUSES
        )
        if status == "retired":
            open_visits = store.one(
                "SELECT COUNT(*) AS n FROM education_visits"
                " WHERE programme_id = ? AND visit_on >= ?"
                " AND status IN ('enquiry', 'provisional', 'confirmed')",
                (row["id"], on.isoformat()),
            )
            if open_visits and int(open_visits["n"]):
                raise ConflictError(
                    f"{row['code']} still has {open_visits['n']} open"
                    " future visits; settle them before retiring it"
                )
        store.execute(
            "UPDATE education_programmes SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "education.programme.status",
            "education_programmes",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason},
        )
        return _programme_view(store, get_programme(store, int(row["id"])))


def book_visit(
    store: Store,
    actor: str | None,
    *,
    programme_ref: Ref,
    school_name: str,
    visit_on: date,
    pupils: int,
    adults: int,
    lead_teacher: str = "",
    customer_ref: Ref | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    school_name = require_text(school_name, what="school name", max_len=120)
    pupils = require_int_range(pupils, what="pupils", low=1, high=1000)
    adults = require_int_range(adults, what="adults", low=0, high=200)
    on = on or date.today()
    if visit_on < on:
        raise ValidationError(
            f"a visit cannot be booked for {visit_on.isoformat()}, in the past"
        )
    with store.write():
        programme = get_programme(store, programme_ref)
        if programme["status"] != "active":
            raise ConflictError(f"programme {programme['code']} is retired")
        customer_id = (
            int(get_customer(store, customer_ref)["id"])
            if customer_ref is not None
            else None
        )
        code = next_code(store, "education_visits", "EDU")
        visit_id = store.execute(
            "INSERT INTO education_visits (code, programme_id, customer_id,"
            " school_name, visit_on, pupils, adults, lead_teacher,"
            " safeguarding_lead_id, risk_sent_on, risk_ack_on,"
            " deposit_waived, waiver_reason, status, retained_cents,"
            " cancelled_on, cancel_reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, 0, '',"
            " 'enquiry', NULL, NULL, '', ?)",
            (
                code,
                programme["id"],
                customer_id,
                school_name,
                visit_on.isoformat(),
                pupils,
                adults,
                lead_teacher.strip()[:120],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "education.visit.book",
            "education_visits",
            visit_id,
            {"code": code, "programme": programme["code"], "pupils": pupils},
        )
        return _visit_view(store, get_visit(store, visit_id), on)


def _open_visit(store: Store, ref: Ref, what: str) -> dict[str, Any]:
    row = get_visit(store, ref)
    if row["status"] not in OPEN_STATUSES:
        raise ConflictError(f"{row['code']} is {row['status']}; {what} is closed")
    return row


def update_party(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    pupils: int,
    adults: int,
    on: date | None = None,
) -> dict[str, Any]:
    """Change party numbers before confirmation freezes the fee basis."""
    actor = require_actor(actor)
    pupils = require_int_range(pupils, what="pupils", low=1, high=1000)
    adults = require_int_range(adults, what="adults", low=0, high=200)
    on = on or date.today()
    with store.write():
        row = get_visit(store, ref)
        if row["status"] not in ("enquiry", "provisional"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; party numbers are frozen"
            )
        programme = get_programme(store, int(row["programme_id"]))
        fee = _fee_parts(programme, pupils, adults)["fee_cents"]
        paid = _paid_cents(store, int(row["id"]))
        if paid > fee:
            raise ConflictError(
                f"{format_money(paid)} already paid against a new fee of"
                f" {format_money(fee)}; refund the difference first"
            )
        store.execute(
            "UPDATE education_visits SET pupils = ?, adults = ? WHERE id = ?",
            (pupils, adults, row["id"]),
        )
        store.audit(
            actor,
            "education.visit.party",
            "education_visits",
            int(row["id"]),
            {"code": row["code"], "pupils": pupils, "adults": adults},
        )
        return _visit_view(store, get_visit(store, int(row["id"])), on)


def record_risk_assessment(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    sent_on: date,
    ack_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if ack_on is not None and ack_on < sent_on:
        raise ValidationError(
            "the school cannot acknowledge the risk assessment before" " it was sent"
        )
    with store.write():
        row = _open_visit(store, ref, "risk assessment")
        if sent_on.isoformat() > str(row["visit_on"]):
            raise ValidationError("the risk assessment must go out before the visit")
        if ack_on is not None and ack_on.isoformat() > str(row["visit_on"]):
            raise ValidationError("the acknowledgement must land before the visit")
        store.execute(
            "UPDATE education_visits SET risk_sent_on = ?, risk_ack_on = ?"
            " WHERE id = ?",
            (sent_on.isoformat(), ack_on.isoformat() if ack_on else None, row["id"]),
        )
        store.audit(
            actor,
            "education.visit.risk",
            "education_visits",
            int(row["id"]),
            {"code": row["code"], "sent_on": sent_on.isoformat()},
        )
        return _visit_view(store, get_visit(store, int(row["id"])), on)


def assign_safeguarding_lead(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    person_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = _open_visit(store, ref, "safeguarding lead")
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " they cannot be safeguarding lead"
            )
        store.execute(
            "UPDATE education_visits SET safeguarding_lead_id = ? WHERE id = ?",
            (person["id"], row["id"]),
        )
        store.audit(
            actor,
            "education.visit.safeguarding",
            "education_visits",
            int(row["id"]),
            {"code": row["code"], "lead": person["code"]},
        )
        return _visit_view(store, get_visit(store, int(row["id"])), on)


def waive_deposit(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="waiver reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_visit(store, ref)
        if row["status"] not in ("enquiry", "provisional"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; the deposit question" " is settled"
            )
        if row["deposit_waived"]:
            raise ConflictError(f"{row['code']}'s deposit is already waived")
        store.execute(
            "UPDATE education_visits SET deposit_waived = 1,"
            " waiver_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "education.visit.waive_deposit",
            "education_visits",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _visit_view(store, get_visit(store, int(row["id"])), on)


def record_payment(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    amount_cents: int,
    method: str = "bank",
    reference: str = "",
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, PAYMENT_KINDS, "payment kind")
    require_choice(method, PAYMENT_METHODS, "payment method")
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=1, high=10_000_000
    )
    on = on or date.today()
    if kind == "refund":
        reason = require_text(reason, what="refund reason", max_len=300)
    with store.write():
        row = get_visit(store, ref)
        programme = get_programme(store, int(row["programme_id"]))
        fee = _fee_parts(programme, int(row["pupils"]), int(row["adults"]))["fee_cents"]
        paid = _paid_cents(store, int(row["id"]))
        if kind == "refund":
            if row["status"] not in ("cancelled", "no_show"):
                raise ConflictError(
                    f"{row['code']} is {row['status']}; refunds follow a"
                    " cancellation or no-show"
                )
            refundable = paid - int(row["retained_cents"] or 0)
            if amount_cents > refundable:
                raise ConflictError(
                    f"only {format_money(max(0, refundable))} is refundable"
                    f" on {row['code']}"
                )
        else:
            if row["status"] in ("cancelled", "no_show"):
                raise ConflictError(
                    f"{row['code']} is {row['status']}; no more payments"
                )
            if paid + amount_cents > fee:
                raise ConflictError(
                    f"fee is {format_money(fee)} and {format_money(paid)}"
                    " is paid; this payment overpays the visit"
                )
        code = next_code(store, "education_payments", "EDP")
        payment_id = store.execute(
            "INSERT INTO education_payments (code, visit_id, kind,"
            " amount_cents, method, reference, reason, on_date, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                kind,
                amount_cents,
                method,
                reference.strip()[:80],
                reason.strip()[:300],
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            f"education.payment.{kind}",
            "education_payments",
            payment_id,
            {"code": code, "visit": row["code"], "amount_cents": amount_cents},
        )
        return _visit_view(store, get_visit(store, int(row["id"])), on)


def set_visit_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_visit(store, ref)
        check_transition("education visit", str(row["status"]), status, VISIT_STATUSES)
        programme = get_programme(store, int(row["programme_id"]))
        fee = _fee_parts(programme, int(row["pupils"]), int(row["adults"]))["fee_cents"]
        retained: int | None = None
        if status == "provisional" and str(row["visit_on"]) < on.isoformat():
            raise ConflictError(
                f"visit date {row['visit_on']} has passed; it cannot be"
                " held provisionally"
            )
        if status == "confirmed":
            paid = _paid_cents(store, int(row["id"]))
            fee_parts = _fee_parts(programme, int(row["pupils"]), int(row["adults"]))
            reasons = _readiness(store, programme, row, fee_parts, paid, on)
            if reasons:
                raise ConflictError(
                    f"{row['code']} is not ready to confirm: " + "; ".join(reasons)
                )
        if status == "completed" and on.isoformat() < str(row["visit_on"]):
            raise ValidationError("a visit cannot be completed before it happens")
        if status == "no_show":
            if on.isoformat() < str(row["visit_on"]):
                raise ValidationError("a school cannot no-show before the visit date")
            reason = require_text(reason, what="no-show reason", max_len=300)
            retained = fee
        if status == "cancelled":
            reason = require_text(reason, what="cancel reason", max_len=300)
            days_before = (date.fromisoformat(str(row["visit_on"])) - on).days
            if days_before < 0:
                raise ValidationError(
                    "the visit date has passed; complete it or mark"
                    " it no_show instead of cancelling"
                )
            retained = cancellation_retained_cents(fee, days_before)
        store.execute(
            "UPDATE education_visits SET status = ?, retained_cents = ?,"
            " cancelled_on = ?, cancel_reason = ? WHERE id = ?",
            (
                status,
                retained,
                on.isoformat() if status in ("cancelled", "no_show") else None,
                reason.strip()[:300] if status in ("cancelled", "no_show") else "",
                row["id"],
            ),
        )
        store.audit(
            actor,
            "education.visit.status",
            "education_visits",
            int(row["id"]),
            {"code": row["code"], "status": status, "retained_cents": retained},
        )
        return _visit_view(store, get_visit(store, int(row["id"])), on)


def reschedule_visit(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    new_visit_on: date,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="reschedule reason", max_len=300)
    on = on or date.today()
    if new_visit_on < on:
        raise ValidationError("a visit cannot move into the past")
    with store.write():
        row = _open_visit(store, ref, "rescheduling")
        if new_visit_on.isoformat() == str(row["visit_on"]):
            raise ValidationError(f"{row['code']} is already on that date")
        if row["risk_ack_on"] and str(row["risk_ack_on"]) > (new_visit_on.isoformat()):
            raise ConflictError(
                "the risk acknowledgement lands after the new date;"
                " re-send the assessment for the new day"
            )
        # Facilitators keep their sessions; the new date must not
        # double-book any of them against other visits that day.
        for session in _sessions(store, int(row["id"])):
            if session["status"] != "active" or not session["facilitator_id"]:
                continue
            start = int(session["start_min"])
            end = start + int(session["duration_minutes"])
            clash = store.one(
                "SELECT s.code FROM education_sessions s"
                " JOIN education_visits v ON v.id = s.visit_id"
                " WHERE s.facilitator_id = ? AND s.status = 'active'"
                " AND v.id != ? AND v.visit_on = ?"
                " AND v.status NOT IN ('cancelled', 'no_show')"
                " AND s.start_min < ? AND ? < s.start_min + s.duration_minutes",
                (
                    session["facilitator_id"],
                    row["id"],
                    new_visit_on.isoformat(),
                    end,
                    start,
                ),
            )
            if clash:
                raise ConflictError(
                    f"facilitator {session['facilitator_code']} already"
                    f" leads {clash['code']} then on"
                    f" {new_visit_on.isoformat()}"
                )
        store.execute(
            "UPDATE education_visits SET visit_on = ? WHERE id = ?",
            (new_visit_on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "education.visit.reschedule",
            "education_visits",
            int(row["id"]),
            {
                "code": row["code"],
                "from": row["visit_on"],
                "to": new_visit_on.isoformat(),
                "reason": reason,
            },
        )
        return _visit_view(store, get_visit(store, int(row["id"])), on)


def add_session(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    title: str,
    start_min: int,
    duration_minutes: int,
    facilitator_ref: Ref | None = None,
    station_ref: Ref | None = None,
    room_name: str = "",
    room_capacity: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, SESSION_KINDS, "session kind")
    title = require_text(title, what="session title", max_len=120)
    start_min = require_int_range(start_min, what="start_min", low=0, high=1439)
    duration_minutes = require_int_range(
        duration_minutes, what="duration_minutes", low=5, high=480
    )
    if start_min + duration_minutes > 24 * 60:
        raise ValidationError("a session cannot run past midnight")
    if room_capacity is not None:
        room_capacity = require_int_range(
            room_capacity, what="room_capacity", low=1, high=1000
        )
    on = on or date.today()
    with store.write():
        row = _open_visit(store, ref, "timetabling")
        programme = get_programme(store, int(row["programme_id"]))
        if kind == "train_ride" and not programme["requires_train"]:
            raise ValidationError(
                f"programme {programme['code']} does not ride the train;"
                " it cannot timetable a train_ride"
            )
        party = int(row["pupils"]) + int(row["adults"])
        if kind == "lunch" and room_capacity is None:
            raise ValidationError(
                "a lunch session names its room capacity so the whole"
                " party can be seated"
            )
        if room_capacity is not None and room_capacity < party:
            raise ConflictError(f"room seats {room_capacity} but the party is {party}")
        facilitator_id: int | None = None
        facilitator_code = ""
        if facilitator_ref is not None:
            person = get_person(store, facilitator_ref)
            if person["status"] != "active":
                raise ConflictError(
                    f"{person['code']} is {person['status']}, not active;"
                    " they cannot facilitate"
                )
            facilitator_id = int(person["id"])
            facilitator_code = str(person["code"])
        station_id = (
            int(get_station(store, station_ref)["id"])
            if station_ref is not None
            else int(programme["station_id"])
        )
        end = start_min + duration_minutes
        active = [
            s for s in _sessions(store, int(row["id"])) if s["status"] == "active"
        ]
        for other in active:
            other_start = int(other["start_min"])
            other_end = other_start + int(other["duration_minutes"])
            if start_min < other_end and other_start < end:
                raise ConflictError(
                    f"overlaps {other['code']} ({other['kind']}"
                    f" {format_time(other_start)}-{format_time(other_end)})"
                    f" on {row['code']}"
                )
        starts = [start_min] + [int(s["start_min"]) for s in active]
        ends = [end] + [
            int(s["start_min"]) + int(s["duration_minutes"]) for s in active
        ]
        span = max(ends) - min(starts)
        if span > int(programme["duration_minutes"]):
            raise ConflictError(
                f"the day would span {span} minutes; programme"
                f" {programme['code']} lasts"
                f" {programme['duration_minutes']}"
            )
        if facilitator_id is not None:
            clash = store.one(
                "SELECT s.code, v.code AS visit_code"
                " FROM education_sessions s"
                " JOIN education_visits v ON v.id = s.visit_id"
                " WHERE s.facilitator_id = ? AND s.status = 'active'"
                " AND v.id != ? AND v.visit_on = ?"
                " AND v.status NOT IN ('cancelled', 'no_show')"
                " AND s.start_min < ? AND ? < s.start_min + s.duration_minutes",
                (facilitator_id, row["id"], row["visit_on"], end, start_min),
            )
            if clash:
                raise ConflictError(
                    f"{facilitator_code} already leads {clash['code']}"
                    f" on {clash['visit_code']} at that time"
                )
        code = next_code(store, "education_sessions", "EDS")
        session_id = store.execute(
            "INSERT INTO education_sessions (code, visit_id, kind, title,"
            " start_min, duration_minutes, station_id, facilitator_id,"
            " room_name, room_capacity, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                row["id"],
                kind,
                title,
                start_min,
                duration_minutes,
                station_id,
                facilitator_id,
                room_name.strip()[:80],
                room_capacity,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "education.session.add",
            "education_sessions",
            session_id,
            {"code": code, "visit": row["code"], "kind": kind},
        )
        return show_visit(store, int(row["id"]), on=on)


def cancel_session(
    store: Store,
    actor: str | None,
    session_code: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        session = store.one(
            "SELECT * FROM education_sessions WHERE code = ?",
            (session_code.strip().upper(),),
        )
        if session is None:
            raise NotFoundError(f"no such education session: {session_code!r}")
        if session["status"] != "active":
            raise ConflictError(f"session {session['code']} is already cancelled")
        visit = get_visit(store, int(session["visit_id"]))
        if visit["status"] not in OPEN_STATUSES:
            raise ConflictError(
                f"{visit['code']} is {visit['status']}; its timetable" " is history"
            )
        store.execute(
            "UPDATE education_sessions SET status = 'cancelled' WHERE id = ?",
            (session["id"],),
        )
        store.audit(
            actor,
            "education.session.cancel",
            "education_sessions",
            int(session["id"]),
            {"code": session["code"], "visit": visit["code"], "reason": reason},
        )
        return show_visit(store, int(visit["id"]), on=on)


def record_feedback(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    rating: int,
    would_return: bool,
    teacher_name: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    rating = require_int_range(rating, what="rating", low=1, high=5)
    on = on or date.today()
    with store.write():
        row = get_visit(store, ref)
        if row["status"] != "completed":
            raise ConflictError(
                f"{row['code']} is {row['status']}; feedback follows a"
                " completed visit"
            )
        if on.isoformat() < str(row["visit_on"]):
            raise ValidationError("feedback cannot predate the visit")
        if store.one(
            "SELECT id FROM education_feedback WHERE visit_id = ?", (row["id"],)
        ):
            raise ConflictError(f"{row['code']} already has feedback")
        code = next_code(store, "education_feedback", "EDF")
        feedback_id = store.execute(
            "INSERT INTO education_feedback (code, visit_id, rating,"
            " would_return, teacher_name, notes, on_date, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                rating,
                1 if would_return else 0,
                teacher_name.strip()[:120],
                notes.strip()[:500],
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "education.feedback",
            "education_feedback",
            feedback_id,
            {"code": code, "visit": row["code"], "rating": rating},
        )
        return show_visit(store, int(row["id"]), on=on)


def list_programmes(
    store: Store,
    *,
    band: str | None = None,
    status: str | None = None,
    station_ref: Ref | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    for value, column, choices in (
        (band, "band", BANDS),
        (status, "status", tuple(PROGRAMME_STATUSES)),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM education_programmes{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_programme_view(store, row) for row in rows]


def show_programme(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_programme(store, ref)
    view = _programme_view(store, row)
    upcoming = store.all(
        "SELECT * FROM education_visits WHERE programme_id = ?"
        " AND status IN ('enquiry', 'provisional', 'confirmed')"
        " ORDER BY visit_on, code",
        (row["id"],),
    )
    view["open_visits"] = [_visit_view(store, visit, on) for visit in upcoming]
    return view


def list_visits(
    store: Store,
    *,
    status: str | None = None,
    programme_ref: Ref | None = None,
    from_on: date | None = None,
    to_on: date | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(VISIT_STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if programme_ref is not None:
        clauses.append("programme_id = ?")
        params.append(int(get_programme(store, programme_ref)["id"]))
    if from_on is not None:
        clauses.append("visit_on >= ?")
        params.append(from_on.isoformat())
    if to_on is not None:
        clauses.append("visit_on <= ?")
        params.append(to_on.isoformat())
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM education_visits{where} ORDER BY visit_on, code",  # noqa: S608
        tuple(params),
    )
    return [_visit_view(store, row, on) for row in rows]


def show_visit(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_visit(store, ref)
    view = _visit_view(store, row, on)
    view["timetable"] = [_session_view(s) for s in _sessions(store, int(row["id"]))]
    view["payments"] = [
        {
            "code": p["code"],
            "kind": p["kind"],
            "amount_cents": p["amount_cents"],
            "method": p["method"],
            "reference": p["reference"],
            "reason": p["reason"],
            "on": p["on_date"],
        }
        for p in store.all(
            "SELECT * FROM education_payments WHERE visit_id = ?"
            " ORDER BY on_date, id",
            (row["id"],),
        )
    ]
    feedback = store.one(
        "SELECT * FROM education_feedback WHERE visit_id = ?", (row["id"],)
    )
    view["feedback"] = (
        {
            "code": feedback["code"],
            "rating": feedback["rating"],
            "would_return": bool(feedback["would_return"]),
            "teacher_name": feedback["teacher_name"],
            "notes": feedback["notes"],
            "on": feedback["on_date"],
        }
        if feedback
        else None
    )
    return view


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    horizon = (on + timedelta(days=DUE_WINDOW_DAYS)).isoformat()
    visits = list_visits(store, on=on)
    unready = [
        {
            "visit": v["code"],
            "school_name": v["school_name"],
            "visit_on": v["visit_on"],
            "status": v["status"],
            "reasons": v["readiness_reasons"],
        }
        for v in visits
        if v["status"] in ("enquiry", "provisional")
        and on.isoformat() <= str(v["visit_on"]) <= horizon
        and v["readiness_reasons"]
    ]
    unpaid = [
        {
            "visit": v["code"],
            "school_name": v["school_name"],
            "visit_on": v["visit_on"],
            "balance_cents": v["balance_cents"],
        }
        for v in visits
        if v["status"] in ("confirmed", "completed") and v["balance_cents"] > 0
    ]
    refunds = [
        {
            "visit": v["code"],
            "school_name": v["school_name"],
            "refund_due_cents": v["refund_due_cents"],
        }
        for v in visits
        if v["refund_due_cents"] > 0
    ]
    awaiting_feedback = [
        {"visit": v["code"], "school_name": v["school_name"], "visit_on": v["visit_on"]}
        for v in visits
        if v["status"] == "completed"
        and store.one(
            "SELECT id FROM education_feedback WHERE visit_id = ?", (v["id"],)
        )
        is None
    ]
    return {
        "on": on.isoformat(),
        "unready_visits": unready,
        "unpaid_balances": unpaid,
        "refunds_due": refunds,
        "awaiting_feedback": awaiting_feedback,
        "count": len(unready) + len(unpaid) + len(refunds) + len(awaiting_feedback),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    visits = list_visits(store, on=on)
    by_status: dict[str, int] = {}
    for view in visits:
        by_status[view["status"]] = by_status.get(view["status"], 0) + 1
    pupils_by_band: dict[str, int] = {}
    for view in visits:
        if view["status"] == "completed":
            band = str(view["band"])
            pupils_by_band[band] = pupils_by_band.get(band, 0) + int(view["pupils"])
    feedback = store.one(
        "SELECT COUNT(*) AS n, AVG(rating) AS average,"
        " COALESCE(SUM(would_return), 0) AS would_return_count"
        " FROM education_feedback"
    )
    collected = store.one(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'refund' THEN -amount_cents"
        " ELSE amount_cents END), 0) AS total FROM education_payments"
    )
    facilitators = store.all(
        "SELECT p.code AS person, COUNT(*) AS sessions,"
        " COALESCE(SUM(s.duration_minutes), 0) AS minutes"
        " FROM education_sessions s"
        " JOIN education_visits v ON v.id = s.visit_id"
        " JOIN people p ON p.id = s.facilitator_id"
        " WHERE s.status = 'active' AND v.visit_on >= ?"
        " AND v.status NOT IN ('cancelled', 'no_show')"
        " GROUP BY p.code ORDER BY minutes DESC, p.code",
        (on.isoformat(),),
    )
    upcoming = [
        {
            "visit": v["code"],
            "school_name": v["school_name"],
            "programme": v["programme"],
            "visit_on": v["visit_on"],
            "pupils": v["pupils"],
            "status": v["status"],
        }
        for v in visits
        if v["status"] in OPEN_STATUSES and str(v["visit_on"]) >= on.isoformat()
    ]
    average = feedback["average"] if feedback else None
    return {
        "on": on.isoformat(),
        "programmes": len(list_programmes(store)),
        "visits": len(visits),
        "by_status": by_status,
        "pupils_reached": sum(pupils_by_band.values()),
        "pupils_by_band": pupils_by_band,
        "fees_cents": sum(
            v["fee_cents"] for v in visits if v["status"] in ("confirmed", "completed")
        ),
        "collected_cents": int(collected["total"]) if collected else 0,
        "outstanding_cents": sum(
            v["balance_cents"]
            for v in visits
            if v["status"] in ("confirmed", "completed")
        ),
        "refunds_due_cents": sum(v["refund_due_cents"] for v in visits),
        "feedback_count": int(feedback["n"]) if feedback else 0,
        "average_rating": round(float(average), 2) if average else None,
        "would_return": int(feedback["would_return_count"]) if feedback else 0,
        "upcoming": upcoming,
        "facilitator_load": [
            {
                "person": row["person"],
                "sessions": int(row["sessions"]),
                "minutes": int(row["minutes"]),
            }
            for row in facilitators
        ],
    }
