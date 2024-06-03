"""Filming: location shoots, recces, exclusive days and the fee ledger.

A production company enquires, walks the line on a recce, is quoted
a fee, and only confirms once the paperwork is real: a suitable or
conditional recce on file, at least one dated location, every
requirement agreed or declined, an insurance certificate reference,
an approved risk assessment, and the deposit in hand.  Readiness is
derived, never asserted: the view lists exactly what still blocks
confirmation.

Locations are station days with start and end minutes.  An
exclusive day shuts the station to other cameras: two confirmed or
shooting productions cannot overlap at a station when either holds
it exclusively, while two non-exclusive units may share a platform.
The clash is checked when a shoot confirms and again if a confirmed
shoot books another day.

Money stays in a ledger on the shoot -- quoted fee, agreed fee at
confirmation, deposit percentage, deposit/balance/refund payments
that can never overpay the fee.  Cancelling a confirmed shoot is
priced by notice before the first location day: over thirty days
the deposit only, eight to thirty half the fee, a week or less the
whole fee.  A wrapped shoot is invoiced from the ledger and closes
only when the balance is settled; a cancelled one closes once what
is held equals the cancellation fee.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import get_customer
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_time, require_choice, require_int_range, require_text

Ref = str | int
KINDS = ("feature", "drama", "commercial", "documentary", "stills", "music_video")
STATUSES: dict[str, tuple[str, ...]] = {
    "enquiry": ("recce", "cancelled"),
    "recce": ("quoted", "cancelled"),
    "quoted": ("confirmed", "cancelled"),
    "confirmed": ("shooting", "cancelled"),
    "shooting": ("wrapped",),
    "wrapped": ("invoiced",),
    "invoiced": ("closed",),
    "cancelled": ("closed",),
    "closed": (),
}
REQUIREMENT_KINDS = (
    "locomotive",
    "carriages",
    "station_dressing",
    "catering",
    "parking",
    "night_shoot",
)
REQUIREMENT_STATUSES = ("requested", "agreed", "declined")
RECCE_OUTCOMES = ("suitable", "unsuitable", "conditional")
PAYMENT_KINDS = ("deposit", "balance", "refund")
DEFAULT_DEPOSIT_PERCENT = 25
MAX_FEE_CENTS = 100_000_000


def get_shoot(store: Store, ref: Ref) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "film_shoots", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such film shoot: {ref!r}")
    return row


def _locations(store: Store, shoot_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT l.*, s.code AS station_code FROM film_locations l"
        " JOIN stations s ON s.id = l.station_id"
        " WHERE l.shoot_id = ? ORDER BY l.on_date, l.start_min, l.id",
        (shoot_id,),
    )


def _requirements(store: Store, shoot_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM film_requirements WHERE shoot_id = ? ORDER BY kind",
        (shoot_id,),
    )


def _recces(store: Store, shoot_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT r.*, s.code AS station_code, p.code AS by_code"
        " FROM film_recces r JOIN stations s ON s.id = r.station_id"
        " JOIN people p ON p.id = r.by_id"
        " WHERE r.shoot_id = ? ORDER BY r.on_date, r.id",
        (shoot_id,),
    )


def _payments(store: Store, shoot_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM film_payments WHERE shoot_id = ? ORDER BY on_date, id",
        (shoot_id,),
    )


def _paid_cents(store: Store, shoot_id: int) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(CASE WHEN kind = 'refund' THEN -amount_cents"
        " ELSE amount_cents END), 0) AS paid FROM film_payments"
        " WHERE shoot_id = ?",
        (shoot_id,),
    )
    return int(row["paid"]) if row else 0


def _fee_cents(row: dict[str, Any]) -> int | None:
    fee = row["agreed_cents"] if row["agreed_cents"] is not None else row["quote_cents"]
    return int(fee) if fee is not None else None


def _deposit_due_cents(row: dict[str, Any]) -> int | None:
    fee = _fee_cents(row)
    if fee is None:
        return None
    # Rounded up: a deposit is never a cent short of its percentage.
    return (fee * int(row["deposit_percent"]) + 99) // 100


def _readiness_reasons(
    store: Store, row: dict[str, Any], locations: list[dict[str, Any]]
) -> list[str]:
    """What still blocks confirmation, derived from the shoot's file."""
    shoot_id = int(row["id"])
    reasons: list[str] = []
    recces = _recces(store, shoot_id)
    if not any(r["outcome"] in ("suitable", "conditional") for r in recces):
        reasons.append("no suitable or conditional recce recorded")
    if not locations:
        reasons.append("no location day booked")
    undecided = [
        r["kind"] for r in _requirements(store, shoot_id) if r["status"] == "requested"
    ]
    if undecided:
        reasons.append("requirements still undecided: " + ", ".join(undecided))
    if not str(row["insurance_ref"]):
        reasons.append("no insurance certificate reference")
    if not row["risk_assessment_approved"]:
        reasons.append("risk assessment not approved")
    due = _deposit_due_cents(row)
    if due is None:
        reasons.append("not quoted yet")
    elif _paid_cents(store, shoot_id) < due:
        reasons.append(
            f"deposit short: {_paid_cents(store, shoot_id)} of {due} cents held"
        )
    return reasons


def _location_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "code": row["code"],
        "station": row["station_code"],
        "on": row["on_date"],
        "start": format_time(int(row["start_min"])),
        "end": format_time(int(row["end_min"])),
        "start_min": row["start_min"],
        "end_min": row["end_min"],
        "exclusive": bool(row["exclusive"]),
        "note": row["note"],
        "actual_start": (
            format_time(int(row["actual_start_min"]))
            if row["actual_start_min"] is not None
            else None
        ),
        "actual_end": (
            format_time(int(row["actual_end_min"]))
            if row["actual_end_min"] is not None
            else None
        ),
        "wrap_note": row["wrap_note"],
        "reported_on": row["reported_on"],
    }


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    shoot_id = int(row["id"])
    locations = _locations(store, shoot_id)
    fee = _fee_cents(row)
    paid = _paid_cents(store, shoot_id)
    upcoming = [loc for loc in locations if str(loc["on_date"]) >= on.isoformat()]
    reasons = _readiness_reasons(store, row, locations)
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "company": row["company"],
        "customer": (
            get_customer(store, int(row["customer_id"]))["code"]
            if row["customer_id"] is not None
            else None
        ),
        "kind": row["kind"],
        "status": row["status"],
        "enquiry_on": row["enquiry_on"],
        "quote_cents": row["quote_cents"],
        "agreed_cents": row["agreed_cents"],
        "deposit_percent": row["deposit_percent"],
        "deposit_due_cents": _deposit_due_cents(row),
        "paid_cents": paid,
        "balance_cents": fee - paid if fee is not None else None,
        "insurance_ref": row["insurance_ref"],
        "risk_assessment_approved": bool(row["risk_assessment_approved"]),
        "location_days": len(locations),
        "first_location_on": locations[0]["on_date"] if locations else None,
        "last_location_on": locations[-1]["on_date"] if locations else None,
        "next_location": _location_view(upcoming[0]) if upcoming else None,
        "ready_to_confirm": row["status"] == "quoted" and not reasons,
        "readiness_reasons": (
            reasons if row["status"] in ("enquiry", "recce", "quoted") else []
        ),
        "cancelled_on": row["cancelled_on"],
        "cancellation_fee_cents": row["cancellation_fee_cents"],
    }


def _clashes(
    store: Store,
    shoot_id: int,
    *,
    station_id: int,
    on_date: str,
    start_min: int,
    end_min: int,
    exclusive: bool,
) -> list[dict[str, Any]]:
    """Confirmed/shooting location days this booking would collide with.

    A collision needs an overlap at the same station on the same
    date where at least one side holds the station exclusively.
    """
    return store.all(
        "SELECT l.code, l.exclusive, s.code AS shoot_code, s.title"
        " FROM film_locations l JOIN film_shoots s ON s.id = l.shoot_id"
        " WHERE l.shoot_id <> ? AND l.station_id = ? AND l.on_date = ?"
        " AND s.status IN ('confirmed', 'shooting')"
        " AND l.start_min < ? AND ? < l.end_min"
        " AND (l.exclusive = 1 OR ? = 1)"
        " ORDER BY l.start_min, l.id",
        (shoot_id, station_id, on_date, end_min, start_min, 1 if exclusive else 0),
    )


def _require_no_clash(
    store: Store, row: dict[str, Any], locations: list[dict[str, Any]]
) -> None:
    for loc in locations:
        clashes = _clashes(
            store,
            int(row["id"]),
            station_id=int(loc["station_id"]),
            on_date=str(loc["on_date"]),
            start_min=int(loc["start_min"]),
            end_min=int(loc["end_min"]),
            exclusive=bool(loc["exclusive"]),
        )
        if clashes:
            other = clashes[0]
            raise ConflictError(
                f"{loc['station_code']} on {loc['on_date']}"
                f" {format_time(int(loc['start_min']))}-"
                f"{format_time(int(loc['end_min']))} clashes with"
                f" {other['shoot_code']} ({other['title']}), which holds"
                " the station then"
            )


def add_shoot(
    store: Store,
    actor: str | None,
    *,
    title: str,
    company: str,
    kind: str,
    customer_ref: Ref | None = None,
    enquiry_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="production title", max_len=160)
    company = require_text(company, what="production company", max_len=160)
    require_choice(kind, KINDS, "kind")
    enquiry_on = enquiry_on or date.today()
    with store.write():
        customer_id = (
            int(get_customer(store, customer_ref)["id"])
            if customer_ref is not None
            else None
        )
        code = next_code(store, "film_shoots", "FILM")
        shoot_id = store.execute(
            "INSERT INTO film_shoots (code, title, company, customer_id,"
            " kind, status, enquiry_on, deposit_percent, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'enquiry', ?, ?, ?)",
            (
                code,
                title,
                company,
                customer_id,
                kind,
                enquiry_on.isoformat(),
                DEFAULT_DEPOSIT_PERCENT,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "film.add",
            "film_shoots",
            shoot_id,
            {"code": code, "title": title, "kind": kind},
        )
        return _view(store, get_shoot(store, shoot_id), enquiry_on)


def record_recce(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    station_ref: Ref,
    by_ref: Ref,
    outcome: str,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(outcome, RECCE_OUTCOMES, "recce outcome")
    on = on or date.today()
    if outcome == "conditional" and not note.strip():
        raise ValidationError("a conditional recce says what the conditions are")
    with store.write():
        row = get_shoot(store, ref)
        if row["status"] not in ("enquiry", "recce", "quoted"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; the recce stage is past"
            )
        station_id = int(get_station(store, station_ref)["id"])
        by_id = int(get_person(store, by_ref)["id"])
        code = next_code(store, "film_recces", "FREC")
        recce_id = store.execute(
            "INSERT INTO film_recces (code, shoot_id, station_id, by_id,"
            " on_date, outcome, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                station_id,
                by_id,
                on.isoformat(),
                outcome,
                note.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "film.recce",
            "film_recces",
            recce_id,
            {"code": code, "shoot": row["code"], "outcome": outcome},
        )
        if row["status"] == "enquiry":
            check_transition("film shoot", "enquiry", "recce", STATUSES)
            store.execute(
                "UPDATE film_shoots SET status = 'recce' WHERE id = ?", (row["id"],)
            )
        return _view(store, get_shoot(store, int(row["id"])), on)


def add_location(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    station_ref: Ref,
    on_date: date,
    start_min: int,
    end_min: int,
    exclusive: bool = False,
    note: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    start_min = require_int_range(start_min, what="start_min", low=0, high=1439)
    end_min = require_int_range(end_min, what="end_min", low=1, high=1440)
    if end_min <= start_min:
        raise ValidationError("a location day ends after it starts")
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        if row["status"] not in ("enquiry", "recce", "quoted", "confirmed"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; no more location days"
            )
        station = get_station(store, station_ref)
        own = [
            loc
            for loc in _locations(store, int(row["id"]))
            if int(loc["station_id"]) == int(station["id"])
            and str(loc["on_date"]) == on_date.isoformat()
            and int(loc["start_min"]) < end_min
            and start_min < int(loc["end_min"])
        ]
        if own:
            raise ConflictError(
                f"{row['code']} already holds {station['code']} then"
                f" ({own[0]['code']}); one unit, one booking"
            )
        if row["status"] == "confirmed":
            _require_no_clash(
                store,
                row,
                [
                    {
                        "station_id": station["id"],
                        "station_code": station["code"],
                        "on_date": on_date.isoformat(),
                        "start_min": start_min,
                        "end_min": end_min,
                        "exclusive": 1 if exclusive else 0,
                    }
                ],
            )
        code = next_code(store, "film_locations", "FLOC")
        location_id = store.execute(
            "INSERT INTO film_locations (code, shoot_id, station_id,"
            " on_date, start_min, end_min, exclusive, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                int(station["id"]),
                on_date.isoformat(),
                start_min,
                end_min,
                1 if exclusive else 0,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "film.location.add",
            "film_locations",
            location_id,
            {
                "code": code,
                "shoot": row["code"],
                "station": station["code"],
                "on": on_date.isoformat(),
                "exclusive": bool(exclusive),
            },
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def drop_location(
    store: Store,
    actor: str | None,
    location_code: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        loc = store.one(
            "SELECT * FROM film_locations WHERE code = ?",
            (location_code.strip().upper(),),
        )
        if loc is None:
            raise NotFoundError(f"no such film location: {location_code!r}")
        row = get_shoot(store, int(loc["shoot_id"]))
        if row["status"] not in ("enquiry", "recce", "quoted", "confirmed"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; its days are history now"
            )
        if loc["reported_on"] is not None:
            raise ConflictError(f"{loc['code']} has a wrap report; it happened")
        store.execute("DELETE FROM film_locations WHERE id = ?", (loc["id"],))
        store.audit(
            actor,
            "film.location.drop",
            "film_locations",
            int(loc["id"]),
            {"code": loc["code"], "shoot": row["code"]},
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def add_requirement(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    detail: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, REQUIREMENT_KINDS, "requirement kind")
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        if row["status"] not in ("enquiry", "recce", "quoted"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; requirements are settled"
            )
        if store.one(
            "SELECT id FROM film_requirements WHERE shoot_id = ? AND kind = ?",
            (row["id"], kind),
        ):
            raise ConflictError(f"{row['code']} already asks for {kind}")
        code = next_code(store, "film_requirements", "FREQ")
        requirement_id = store.execute(
            "INSERT INTO film_requirements (code, shoot_id, kind, detail,"
            " status, created_at) VALUES (?, ?, ?, ?, 'requested', ?)",
            (code, row["id"], kind, detail.strip()[:300], now_iso()),
        )
        store.audit(
            actor,
            "film.requirement.add",
            "film_requirements",
            requirement_id,
            {"code": code, "shoot": row["code"], "kind": kind},
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def decide_requirement(
    store: Store,
    actor: str | None,
    requirement_code: str,
    *,
    status: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(status, ("agreed", "declined"), "requirement decision")
    on = on or date.today()
    with store.write():
        req = store.one(
            "SELECT * FROM film_requirements WHERE code = ?",
            (requirement_code.strip().upper(),),
        )
        if req is None:
            raise NotFoundError(f"no such film requirement: {requirement_code!r}")
        row = get_shoot(store, int(req["shoot_id"]))
        if row["status"] not in ("enquiry", "recce", "quoted"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; requirements are settled"
            )
        if req["status"] != "requested":
            raise ConflictError(
                f"{req['code']} ({req['kind']}) is already {req['status']}"
            )
        store.execute(
            "UPDATE film_requirements SET status = ? WHERE id = ?",
            (status, req["id"]),
        )
        store.audit(
            actor,
            "film.requirement.decide",
            "film_requirements",
            int(req["id"]),
            {"code": req["code"], "shoot": row["code"], "status": status},
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def record_compliance(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    insurance_ref: str | None = None,
    risk_assessment_approved: bool | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if insurance_ref is None and risk_assessment_approved is None:
        raise ValidationError("record an insurance reference or a risk decision")
    if insurance_ref is not None:
        insurance_ref = require_text(
            insurance_ref, what="insurance certificate reference", max_len=120
        )
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        if row["status"] in ("closed", "cancelled"):
            raise ConflictError(f"{row['code']} is {row['status']}")
        store.execute(
            "UPDATE film_shoots SET insurance_ref = COALESCE(?, insurance_ref),"
            " risk_assessment_approved = COALESCE(?, risk_assessment_approved)"
            " WHERE id = ?",
            (
                insurance_ref,
                None
                if risk_assessment_approved is None
                else (1 if risk_assessment_approved else 0),
                row["id"],
            ),
        )
        store.audit(
            actor,
            "film.compliance",
            "film_shoots",
            int(row["id"]),
            {
                "code": row["code"],
                "insurance_ref": insurance_ref,
                "risk_assessment_approved": risk_assessment_approved,
            },
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def quote(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    quote_cents: int,
    deposit_percent: int = DEFAULT_DEPOSIT_PERCENT,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    quote_cents = require_int_range(
        quote_cents, what="quote_cents", low=1, high=MAX_FEE_CENTS
    )
    deposit_percent = require_int_range(
        deposit_percent, what="deposit_percent", low=0, high=100
    )
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        if row["status"] not in ("recce", "quoted"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; quote after the recce,"
                " before confirmation"
            )
        if not any(
            r["outcome"] in ("suitable", "conditional")
            for r in _recces(store, int(row["id"]))
        ):
            raise ConflictError(
                f"{row['code']} has no suitable or conditional recce;"
                " do not quote a line nobody has walked"
            )
        if not _locations(store, int(row["id"])):
            raise ConflictError(f"{row['code']} has no location day to price")
        if _paid_cents(store, int(row["id"])) > quote_cents:
            raise ConflictError(
                "money already held exceeds the new quote; refund first"
            )
        if row["status"] == "recce":
            check_transition("film shoot", "recce", "quoted", STATUSES)
        store.execute(
            "UPDATE film_shoots SET status = 'quoted', quote_cents = ?,"
            " deposit_percent = ? WHERE id = ?",
            (quote_cents, deposit_percent, row["id"]),
        )
        store.audit(
            actor,
            "film.quote",
            "film_shoots",
            int(row["id"]),
            {
                "code": row["code"],
                "quote_cents": quote_cents,
                "deposit_percent": deposit_percent,
            },
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def record_payment(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str,
    amount_cents: int,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, PAYMENT_KINDS, "payment kind")
    amount_cents = require_int_range(
        amount_cents, what="amount_cents", low=1, high=MAX_FEE_CENTS
    )
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        fee = _fee_cents(row)
        paid = _paid_cents(store, int(row["id"]))
        if kind == "refund":
            if row["status"] == "closed":
                raise ConflictError(f"{row['code']} is closed; its ledger is final")
            if amount_cents > paid:
                raise ConflictError(
                    f"only {paid} cents held on {row['code']};"
                    f" cannot refund {amount_cents}"
                )
        else:
            if fee is None:
                raise ConflictError(f"{row['code']} is not quoted; nothing to pay")
            if row["status"] == "closed":
                raise ConflictError(f"{row['code']} is closed; take no more money")
            if row["status"] == "cancelled":
                # Only settling the cancellation fee itself is taken.
                fee = int(row["cancellation_fee_cents"] or 0)
                if kind != "balance":
                    raise ConflictError(
                        f"{row['code']} is cancelled; only its cancellation"
                        " fee can still be settled"
                    )
            if kind == "deposit" and row["status"] not in ("quoted", "confirmed"):
                raise ConflictError(
                    f"a deposit belongs to a quoted or confirmed shoot,"
                    f" not a {row['status']} one"
                )
            if kind == "balance" and row["status"] in ("enquiry", "recce", "quoted"):
                raise ConflictError(
                    "the balance follows confirmation; take a deposit instead"
                )
            if paid + amount_cents > fee:
                raise ConflictError(
                    f"{row['code']} fee is {fee} cents with {paid} held;"
                    f" {amount_cents} would overpay it"
                )
        code = next_code(store, "film_payments", "FPAY")
        payment_id = store.execute(
            "INSERT INTO film_payments (code, shoot_id, kind, amount_cents,"
            " on_date, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                kind,
                amount_cents,
                on.isoformat(),
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            f"film.payment.{kind}",
            "film_payments",
            payment_id,
            {"code": code, "shoot": row["code"], "amount_cents": amount_cents},
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def confirm(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        check_transition("film shoot", str(row["status"]), "confirmed", STATUSES)
        locations = _locations(store, int(row["id"]))
        reasons = _readiness_reasons(store, row, locations)
        if reasons:
            raise ConflictError(
                f"{row['code']} is not ready to confirm: " + "; ".join(reasons)
            )
        _require_no_clash(store, row, locations)
        store.execute(
            "UPDATE film_shoots SET status = 'confirmed',"
            " agreed_cents = quote_cents WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "film.confirm",
            "film_shoots",
            int(row["id"]),
            {"code": row["code"], "agreed_cents": row["quote_cents"]},
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def cancellation_fee_cents(store: Store, row: dict[str, Any], on: date) -> int:
    """The tiered fee for cancelling ``row`` on ``on``, derived not stored."""
    if row["status"] != "confirmed":
        return 0
    fee = _fee_cents(row) or 0
    locations = _locations(store, int(row["id"]))
    if not locations:
        return 0
    first = date.fromisoformat(str(locations[0]["on_date"]))
    notice_days = (first - on).days
    if notice_days > 30:
        return _deposit_due_cents(row) or 0
    if notice_days >= 8:
        return (fee + 1) // 2
    return fee


def cancel(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        check_transition("film shoot", str(row["status"]), "cancelled", STATUSES)
        fee = cancellation_fee_cents(store, row, on)
        store.execute(
            "UPDATE film_shoots SET status = 'cancelled', cancelled_on = ?,"
            " cancellation_fee_cents = ?, cancel_reason = ? WHERE id = ?",
            (on.isoformat(), fee, reason.strip()[:300], row["id"]),
        )
        store.audit(
            actor,
            "film.cancel",
            "film_shoots",
            int(row["id"]),
            {"code": row["code"], "cancellation_fee_cents": fee},
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def start_shooting(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        check_transition("film shoot", str(row["status"]), "shooting", STATUSES)
        locations = _locations(store, int(row["id"]))
        first = str(locations[0]["on_date"]) if locations else None
        if first is None or on.isoformat() < first:
            raise ConflictError(
                f"{row['code']} first shoots {first}; cameras roll then," " not before"
            )
        store.execute(
            "UPDATE film_shoots SET status = 'shooting' WHERE id = ?", (row["id"],)
        )
        store.audit(
            actor, "film.shooting", "film_shoots", int(row["id"]), {"code": row["code"]}
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def wrap_location(
    store: Store,
    actor: str | None,
    location_code: str,
    *,
    actual_start_min: int,
    actual_end_min: int,
    note: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """The day's wrap report: when cameras actually rolled and stopped."""
    actor = require_actor(actor)
    actual_start_min = require_int_range(
        actual_start_min, what="actual_start_min", low=0, high=1439
    )
    actual_end_min = require_int_range(
        actual_end_min, what="actual_end_min", low=1, high=1440
    )
    if actual_end_min <= actual_start_min:
        raise ValidationError("a wrap report ends after it starts")
    on = on or date.today()
    with store.write():
        loc = store.one(
            "SELECT * FROM film_locations WHERE code = ?",
            (location_code.strip().upper(),),
        )
        if loc is None:
            raise NotFoundError(f"no such film location: {location_code!r}")
        row = get_shoot(store, int(loc["shoot_id"]))
        if row["status"] != "shooting":
            raise ConflictError(
                f"{row['code']} is {row['status']}; wrap reports belong"
                " to a shooting production"
            )
        if loc["reported_on"] is not None:
            raise ConflictError(f"{loc['code']} already has its wrap report")
        if on.isoformat() < str(loc["on_date"]):
            raise ValidationError("a day cannot wrap before it is shot")
        store.execute(
            "UPDATE film_locations SET actual_start_min = ?,"
            " actual_end_min = ?, wrap_note = ?, reported_on = ?"
            " WHERE id = ?",
            (
                actual_start_min,
                actual_end_min,
                note.strip()[:500],
                on.isoformat(),
                loc["id"],
            ),
        )
        store.audit(
            actor,
            "film.location.wrap",
            "film_locations",
            int(loc["id"]),
            {"code": loc["code"], "shoot": row["code"]},
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def wrap(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        check_transition("film shoot", str(row["status"]), "wrapped", STATUSES)
        pending = [
            loc
            for loc in _locations(store, int(row["id"]))
            if loc["reported_on"] is None and str(loc["on_date"]) >= on.isoformat()
        ]
        if pending:
            raise ConflictError(
                f"{row['code']} still has unshot days ahead: "
                + ", ".join(
                    f"{loc['station_code']} {loc['on_date']}" for loc in pending
                )
            )
        store.execute(
            "UPDATE film_shoots SET status = 'wrapped' WHERE id = ?", (row["id"],)
        )
        store.audit(
            actor, "film.wrap", "film_shoots", int(row["id"]), {"code": row["code"]}
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def invoice(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Render the final account from the ledger; the balance falls due."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        check_transition("film shoot", str(row["status"]), "invoiced", STATUSES)
        store.execute(
            "UPDATE film_shoots SET status = 'invoiced' WHERE id = ?", (row["id"],)
        )
        store.audit(
            actor,
            "film.invoice",
            "film_shoots",
            int(row["id"]),
            {
                "code": row["code"],
                "agreed_cents": row["agreed_cents"],
                "paid_cents": _paid_cents(store, int(row["id"])),
            },
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def close(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_shoot(store, ref)
        check_transition("film shoot", str(row["status"]), "closed", STATUSES)
        paid = _paid_cents(store, int(row["id"]))
        if row["status"] == "cancelled":
            owed = int(row["cancellation_fee_cents"] or 0)
            if paid != owed:
                raise ConflictError(
                    f"{row['code']} cancellation fee is {owed} cents with"
                    f" {paid} held; settle or refund the difference first"
                )
        else:
            fee = _fee_cents(row) or 0
            if paid != fee:
                raise ConflictError(
                    f"{row['code']} fee is {fee} cents with {paid} held;"
                    " the balance settles before the file closes"
                )
        store.execute(
            "UPDATE film_shoots SET status = 'closed' WHERE id = ?", (row["id"],)
        )
        store.audit(
            actor, "film.close", "film_shoots", int(row["id"]), {"code": row["code"]}
        )
        return _view(store, get_shoot(store, int(row["id"])), on)


def list_shoots(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    station_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        require_choice(status, tuple(STATUSES), "status")
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        require_choice(kind, KINDS, "kind")
        clauses.append("kind = ?")
        params.append(kind)
    if station_ref is not None:
        clauses.append(
            "id IN (SELECT shoot_id FROM film_locations WHERE station_id = ?)"
        )
        params.append(int(get_station(store, station_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM film_shoots{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_view(store, row, on) for row in rows]


def show_shoot(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_shoot(store, ref)
    view = _view(store, row, on)
    shoot_id = int(row["id"])
    view["locations"] = [_location_view(loc) for loc in _locations(store, shoot_id)]
    view["requirements"] = [
        {
            "code": req["code"],
            "kind": req["kind"],
            "detail": req["detail"],
            "status": req["status"],
        }
        for req in _requirements(store, shoot_id)
    ]
    view["recces"] = [
        {
            "code": recce["code"],
            "station": recce["station_code"],
            "by": recce["by_code"],
            "on": recce["on_date"],
            "outcome": recce["outcome"],
            "note": recce["note"],
        }
        for recce in _recces(store, shoot_id)
    ]
    view["payments"] = [
        {
            "code": payment["code"],
            "kind": payment["kind"],
            "amount_cents": payment["amount_cents"],
            "on": payment["on_date"],
            "note": payment["note"],
        }
        for payment in _payments(store, shoot_id)
    ]
    view["cancellation_fee_if_today_cents"] = (
        cancellation_fee_cents(store, row, on) if row["status"] == "confirmed" else None
    )
    return view


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    shoots = list_shoots(store, on=on)
    pipeline: dict[str, int] = {}
    for view in shoots:
        pipeline[view["status"]] = pipeline.get(view["status"], 0) + 1
    live = ("quoted", "confirmed", "shooting", "wrapped", "invoiced")
    utilisation = store.all(
        "SELECT s.code AS station, COUNT(*) AS days,"
        " SUM(l.exclusive) AS exclusive_days,"
        " SUM(l.end_min - l.start_min) AS minutes"
        " FROM film_locations l JOIN stations s ON s.id = l.station_id"
        " JOIN film_shoots f ON f.id = l.shoot_id"
        " WHERE f.status IN ('confirmed', 'shooting', 'wrapped',"
        " 'invoiced', 'closed')"
        " GROUP BY s.code ORDER BY s.code"
    )
    upcoming = [
        {
            "shoot": view["code"],
            "title": view["title"],
            "status": view["status"],
            "next_location": view["next_location"],
        }
        for view in shoots
        if view["status"] in ("confirmed", "shooting")
        and view["next_location"] is not None
    ]
    upcoming.sort(key=lambda entry: str(entry["next_location"]["on"]))
    return {
        "on": on.isoformat(),
        "shoots": len(shoots),
        "pipeline": pipeline,
        "quoted_cents": sum(
            int(v["quote_cents"] or 0) for v in shoots if v["status"] == "quoted"
        ),
        "confirmed_fees_cents": sum(
            int(v["agreed_cents"] or 0)
            for v in shoots
            if v["status"] in ("confirmed", "shooting", "wrapped", "invoiced")
        ),
        "deposits_held_cents": sum(
            int(v["paid_cents"]) for v in shoots if v["status"] in live
        ),
        "outstanding_cents": sum(
            int(v["balance_cents"] or 0)
            for v in shoots
            if v["status"] in ("wrapped", "invoiced")
        ),
        "cancellation_fees_cents": sum(
            int(v["cancellation_fee_cents"] or 0)
            for v in shoots
            if v["status"] in ("cancelled", "closed")
        ),
        "upcoming": upcoming,
        "station_utilisation": [
            {
                "station": row["station"],
                "days": int(row["days"]),
                "exclusive_days": int(row["exclusive_days"] or 0),
                "minutes": int(row["minutes"] or 0),
            }
            for row in utilisation
        ],
    }
