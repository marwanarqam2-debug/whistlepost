"""Footplate experiences: a paying guest on the footplate, safely.

A session puts one participant beside a named instructor on a named
locomotive for a stated window.  The kind decides what may be sold:
driving and firing are steam work and need a steam locomotive and an
instructor holding that competency in date on the day; a diesel cab
ride needs a diesel and a driver.  The locomotive must be fit on the
session date -- papers in date and no open blocking defect -- when
the session is booked, when it is moved, and again when it is
completed, because a boiler ticket can expire in between.

Money is staged like the rest of the railway: a booking is held with
a deposit of a quarter of the price, confirmation needs that deposit
in hand, completion needs the price paid in full.  Cancelling refunds
by notice: a fortnight or more, everything paid; a week or more,
half; inside a week, nothing -- the coal is already ordered.  A
locomotive and an instructor can each only be in one place, so
overlapping live sessions for either are refused, and a participant
must be old enough for the kind they bought.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import require_actor
from .stock import get_locomotive, locomotive_fitness, open_blocking_defects
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_time, require_choice, require_int_range, require_text

KINDS = ("steam_driver", "steam_fireman", "diesel_cab")
KIND_LOCO = {"steam_driver": "steam", "steam_fireman": "steam", "diesel_cab": "diesel"}
KIND_ROLE = {
    "steam_driver": "driver",
    "steam_fireman": "fireman",
    "diesel_cab": "driver",
}
MIN_AGE = {"steam_driver": 18, "steam_fireman": 16, "diesel_cab": 12}
STATUSES = ("booked", "confirmed", "completed", "cancelled", "no_show")
LIVE = ("booked", "confirmed")
PAYMENT_METHODS = ("cash", "card", "transfer", "voucher")


def _deposit_due(price_cents: int) -> int:
    return -(-price_cents // 4)


def get_session(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "footplate_sessions",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such footplate session: {ref!r}")
    return row


def _check_loco(store: Store, loco: dict[str, Any], kind: str, on: date) -> None:
    if loco["kind"] != KIND_LOCO[kind]:
        raise ConflictError(
            f"{kind} needs a {KIND_LOCO[kind]} locomotive;"
            f" {loco['number']} is {loco['kind']}"
        )
    reasons = locomotive_fitness(loco, on)
    reasons += [
        f"open {d['severity']} defect: {d['title']}"
        for d in open_blocking_defects(store, "locomotive", int(loco["id"]))
    ]
    if reasons:
        raise ConflictError(
            f"{loco['number']} cannot take a footplate guest on"
            f" {on.isoformat()}: " + "; ".join(reasons)
        )


def _check_clash(
    store: Store,
    *,
    loco_id: int,
    instructor_id: int,
    on: date,
    start_min: int,
    end_min: int,
    exclude_id: int | None = None,
) -> None:
    rows = store.all(
        "SELECT id, code, locomotive_id, instructor_id FROM footplate_sessions"
        " WHERE session_on = ? AND status IN ('booked', 'confirmed')"
        " AND start_min < ? AND end_min > ?",
        (on.isoformat(), end_min, start_min),
    )
    for row in rows:
        if exclude_id is not None and int(row["id"]) == exclude_id:
            continue
        if int(row["locomotive_id"]) == loco_id:
            raise ConflictError(
                f"the locomotive already has session {row['code']} then"
            )
        if int(row["instructor_id"]) == instructor_id:
            raise ConflictError(
                f"the instructor already has session {row['code']} then"
            )


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    instructor = get_person(store, int(row["instructor_id"]))
    station = (
        get_station(store, int(row["station_id"]))["code"]
        if row["station_id"] is not None
        else None
    )
    paid = int(row["paid_cents"])
    price = int(row["price_cents"])
    session_on = date.fromisoformat(str(row["session_on"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "locomotive": loco["number"],
        "instructor": instructor["code"],
        "station": station,
        "participant": row["participant_name"],
        "participant_age": row["participant_age"],
        "session_on": row["session_on"],
        "start": format_time(int(row["start_min"])),
        "end": format_time(int(row["end_min"])),
        "minutes": int(row["end_min"]) - int(row["start_min"]),
        "price_cents": price,
        "deposit_due_cents": _deposit_due(price),
        "paid_cents": paid,
        "balance_cents": price - paid,
        "refund_cents": row["refund_cents"],
        "status": row["status"],
        "briefing_signed": bool(row["briefing_signed"]),
        "trips": row["trips"],
        "days_until": (session_on - on).days,
        "cancel_reason": row["cancel_reason"],
    }


def book(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    locomotive_ref: str | int,
    instructor_ref: str | int,
    participant_name: str,
    participant_age: int,
    session_on: date,
    start_min: int,
    end_min: int,
    price_cents: int,
    station_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    kind = require_choice(kind, KINDS, "kind")
    participant_name = require_text(participant_name, what="participant", max_len=120)
    require_int_range(participant_age, what="participant age", low=1, high=120)
    if participant_age < MIN_AGE[kind]:
        raise ValidationError(f"{kind} needs a participant of at least {MIN_AGE[kind]}")
    require_int_range(start_min, what="start", low=0, high=1439)
    require_int_range(end_min, what="end", low=1, high=1440)
    if end_min <= start_min:
        raise ValidationError("a session ends after it starts")
    if end_min - start_min > 480:
        raise ValidationError("no footplate session runs over eight hours")
    require_int_range(price_cents, what="price", low=1, high=10**9)
    if session_on < on:
        raise ValidationError("a session cannot be booked in the past")
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        _check_loco(store, loco, kind, session_on)
        instructor = get_person(store, instructor_ref)
        require_competency(store, instructor, KIND_ROLE[kind], session_on)
        station_id = None
        if station_ref is not None:
            station = get_station(store, station_ref)
            if station["status"] == "closed":
                raise ConflictError(f"{station['code']} is closed")
            station_id = int(station["id"])
        _check_clash(
            store,
            loco_id=int(loco["id"]),
            instructor_id=int(instructor["id"]),
            on=session_on,
            start_min=start_min,
            end_min=end_min,
        )
        code = next_code(store, "footplate_sessions", "FXP")
        session_id = store.execute(
            "INSERT INTO footplate_sessions (code, kind, locomotive_id,"
            " instructor_id, station_id, participant_name, participant_age,"
            " session_on, start_min, end_min, price_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'booked', ?)",
            (
                code,
                kind,
                loco["id"],
                instructor["id"],
                station_id,
                participant_name,
                participant_age,
                session_on.isoformat(),
                start_min,
                end_min,
                price_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "footplate.book",
            "footplate_session",
            session_id,
            {"code": code, "kind": kind, "locomotive": loco["number"]},
        )
        return _view(store, get_session(store, session_id), on)


def pay(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str = "card",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    method = require_choice(method, PAYMENT_METHODS, "method")
    require_int_range(amount_cents, what="payment", low=1, high=10**9)
    with store.write():
        row = get_session(store, ref)
        if row["status"] not in LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}; no payment due")
        balance = int(row["price_cents"]) - int(row["paid_cents"])
        if amount_cents > balance:
            raise ConflictError(
                f"{row['code']} owes {balance} cents; {amount_cents} overpays it"
            )
        store.execute(
            "INSERT INTO footplate_payments (session_id, amount_cents, method,"
            " paid_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (row["id"], amount_cents, method, on.isoformat(), now_iso()),
        )
        store.execute(
            "UPDATE footplate_sessions SET paid_cents = paid_cents + ?" " WHERE id = ?",
            (amount_cents, row["id"]),
        )
        store.audit(
            actor,
            "footplate.pay",
            "footplate_session",
            int(row["id"]),
            {"code": row["code"], "amount_cents": amount_cents},
        )
        return _view(store, get_session(store, int(row["id"])), on)


def confirm(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_session(store, ref)
        if row["status"] != "booked":
            raise ConflictError(f"{row['code']} is {row['status']}, not booked")
        deposit = _deposit_due(int(row["price_cents"]))
        if int(row["paid_cents"]) < deposit:
            raise ConflictError(
                f"{row['code']} needs its {deposit}-cent deposit before"
                f" confirmation; {row['paid_cents']} paid"
            )
        store.execute(
            "UPDATE footplate_sessions SET status = 'confirmed' WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "footplate.confirm",
            "footplate_session",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _view(store, get_session(store, int(row["id"])), on)


def reschedule(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    session_on: date,
    start_min: int | None = None,
    end_min: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if session_on < on:
        raise ValidationError("a session cannot move into the past")
    with store.write():
        row = get_session(store, ref)
        if row["status"] not in LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}")
        start = int(row["start_min"]) if start_min is None else start_min
        end = int(row["end_min"]) if end_min is None else end_min
        require_int_range(start, what="start", low=0, high=1439)
        require_int_range(end, what="end", low=1, high=1440)
        if end <= start:
            raise ValidationError("a session ends after it starts")
        if end - start > 480:
            raise ValidationError("no footplate session runs over eight hours")
        loco = get_locomotive(store, int(row["locomotive_id"]))
        _check_loco(store, loco, str(row["kind"]), session_on)
        instructor = get_person(store, int(row["instructor_id"]))
        require_competency(store, instructor, KIND_ROLE[str(row["kind"])], session_on)
        _check_clash(
            store,
            loco_id=int(loco["id"]),
            instructor_id=int(instructor["id"]),
            on=session_on,
            start_min=start,
            end_min=end,
            exclude_id=int(row["id"]),
        )
        store.execute(
            "UPDATE footplate_sessions SET session_on = ?, start_min = ?,"
            " end_min = ? WHERE id = ?",
            (session_on.isoformat(), start, end, row["id"]),
        )
        store.audit(
            actor,
            "footplate.reschedule",
            "footplate_session",
            int(row["id"]),
            {"code": row["code"], "session_on": session_on.isoformat()},
        )
        return _view(store, get_session(store, int(row["id"])), on)


def cancel(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        row = get_session(store, ref)
        if row["status"] not in LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}")
        notice = (date.fromisoformat(str(row["session_on"])) - on).days
        paid = int(row["paid_cents"])
        refund = paid if notice >= 14 else paid // 2 if notice >= 7 else 0
        store.execute(
            "UPDATE footplate_sessions SET status = 'cancelled',"
            " refund_cents = ?, cancel_reason = ? WHERE id = ?",
            (refund, reason, row["id"]),
        )
        store.audit(
            actor,
            "footplate.cancel",
            "footplate_session",
            int(row["id"]),
            {"code": row["code"], "refund_cents": refund},
        )
        view = _view(store, get_session(store, int(row["id"])), on)
        view["notice_days"] = notice
        return view


def complete(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    trips: int = 1,
    briefing_signed: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(trips, what="trips", low=1, high=50)
    with store.write():
        row = get_session(store, ref)
        if row["status"] != "confirmed":
            raise ConflictError(f"{row['code']} is {row['status']}, not confirmed")
        if on < date.fromisoformat(str(row["session_on"])):
            raise ConflictError(f"{row['code']} has not run yet")
        if not briefing_signed:
            raise ConflictError("no signed safety briefing, no footplate")
        if int(row["paid_cents"]) < int(row["price_cents"]):
            raise ConflictError(
                f"{row['code']} still owes"
                f" {int(row['price_cents']) - int(row['paid_cents'])} cents"
            )
        loco = get_locomotive(store, int(row["locomotive_id"]))
        _check_loco(
            store, loco, str(row["kind"]), date.fromisoformat(str(row["session_on"]))
        )
        store.execute(
            "UPDATE footplate_sessions SET status = 'completed', trips = ?,"
            " briefing_signed = 1 WHERE id = ?",
            (trips, row["id"]),
        )
        store.audit(
            actor,
            "footplate.complete",
            "footplate_session",
            int(row["id"]),
            {"code": row["code"], "trips": trips},
        )
        return _view(store, get_session(store, int(row["id"])), on)


def no_show(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_session(store, ref)
        if row["status"] not in LIVE:
            raise ConflictError(f"{row['code']} is {row['status']}")
        if on < date.fromisoformat(str(row["session_on"])):
            raise ConflictError(f"{row['code']} has not run yet")
        store.execute(
            "UPDATE footplate_sessions SET status = 'no_show', refund_cents = 0"
            " WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "footplate.no_show",
            "footplate_session",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _view(store, get_session(store, int(row["id"])), on)


def list_sessions(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    locomotive_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, STATUSES, "status")
    if kind is not None:
        require_choice(kind, KINDS, "kind")
    sql = "SELECT * FROM footplate_sessions WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if locomotive_ref is not None:
        sql += " AND locomotive_id = ?"
        params.append(get_locomotive(store, locomotive_ref)["id"])
    sql += " ORDER BY session_on, start_min, id"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_session(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_session(store, ref), on or date.today())


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_sessions(store, on=on)
    live = [v for v in views if v["status"] in LIVE]
    return {
        "on": on.isoformat(),
        "deposit_outstanding": [
            {
                "code": v["code"],
                "session_on": v["session_on"],
                "deposit_due_cents": v["deposit_due_cents"],
                "paid_cents": v["paid_cents"],
            }
            for v in live
            if v["paid_cents"] < v["deposit_due_cents"]
        ],
        "balance_due_within_week": [
            {
                "code": v["code"],
                "session_on": v["session_on"],
                "balance_cents": v["balance_cents"],
            }
            for v in live
            if v["balance_cents"] > 0 and 0 <= v["days_until"] <= 7
        ],
        "unconfirmed_within_week": [
            v["code"]
            for v in live
            if v["status"] == "booked" and 0 <= v["days_until"] <= 7
        ],
        "past_unresolved": [v["code"] for v in live if v["days_until"] < 0],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_sessions(store, on=on)
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    for v in views:
        by_status[str(v["status"])] = by_status.get(str(v["status"]), 0) + 1
        by_kind[str(v["kind"])] = by_kind.get(str(v["kind"]), 0) + 1
    completed = [v for v in views if v["status"] == "completed"]
    return {
        "on": on.isoformat(),
        "sessions": len(views),
        "by_status": by_status,
        "by_kind": by_kind,
        "completed_trips": sum(int(v["trips"] or 0) for v in completed),
        "taken_cents": sum(int(v["paid_cents"]) for v in views),
        "refunded_cents": sum(int(v["refund_cents"] or 0) for v in views),
        "outstanding_cents": sum(
            int(v["balance_cents"]) for v in views if v["status"] in LIVE
        ),
        "next_session": next(
            (v["code"] for v in views if v["status"] in LIVE and v["days_until"] >= 0),
            None,
        ),
        "due": due_list(store, on=on),
    }
