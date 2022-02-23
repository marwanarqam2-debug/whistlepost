"""Memberships and donations: the people who keep the line alive.

Membership types carry a price, a duration in months (0 means life)
and a household size cap, so a family membership really covers a
family and no more. Joining and renewing snapshot the price actually
paid; a renewal extends from the current expiry when still in date
(early renewal loses nothing) and from today when lapsed, and a
lapsed member renews back to active. Life members never expire and
cannot renew. The lapse sweep is explicit — status changes are
audited acts, not silent clock effects.

Donations stand alone or attach to a member. Gift Aid is recorded
only where a declaration exists (the member's own flag, or asserted
for a named donor), and the report computes the 25% reclaim so the
treasurer can claim it.
"""

from __future__ import annotations

import calendar
import re
from datetime import date
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, normalize_code, require_int_range, require_text

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PURPOSES = ("general", "locomotive", "track", "station", "appeal")
GIFT_AID_PERCENT = 25


def add_months(start: date, months: int) -> date:
    """Calendar month addition, clamping the day (31 Jan + 1mo)."""
    total = start.year * 12 + (start.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def _type_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "price_cents": row["price_cents"],
        "price": format_money(row["price_cents"]),
        "duration_months": row["duration_months"],
        "life": row["duration_months"] == 0,
        "max_people": row["max_people"],
        "status": row["status"],
    }


def get_type(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "membership_types", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such membership type: {ref!r}")
    return row


def add_type(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    price_cents: int,
    duration_months: int = 12,
    max_people: int = 1,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="membership type code")
    name = require_text(name, what="membership type name", max_len=120)
    require_int_range(price_cents, what="price cents", low=0, high=100_000_000)
    require_int_range(duration_months, what="duration months", low=0, high=600)
    require_int_range(max_people, what="max people", low=1, high=20)
    with store.write():
        if store.one("SELECT id FROM membership_types WHERE code = ?", (code,)):
            raise ConflictError(f"membership type {code} already exists")
        type_id = store.execute(
            "INSERT INTO membership_types (code, name, price_cents,"
            " duration_months, max_people, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (code, name, price_cents, duration_months, max_people, now_iso()),
        )
        store.audit(
            actor, "membership_type.add", "membership_type", type_id, {"code": code}
        )
        return _type_view(get_type(store, type_id))


def set_type_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    if status not in ("active", "retired"):
        raise ValidationError(f"unknown membership type status: {status!r}")
    with store.write():
        row = get_type(store, ref)
        if row["status"] == status:
            raise ConflictError(f"membership type {row['code']} is already {status}")
        store.execute(
            "UPDATE membership_types SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "membership_type.status",
            "membership_type",
            row["id"],
            {"from": row["status"], "to": status},
        )
        return _type_view(get_type(store, row["id"]))


def list_types(store: Store) -> list[dict[str, Any]]:
    return [
        _type_view(r) for r in store.all("SELECT * FROM membership_types ORDER BY code")
    ]


def _member_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    mtype = get_type(store, row["type_id"])
    expired = row["expires_on"] is not None and row["expires_on"] < on.isoformat()
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "email": row["email"],
        "type": mtype["code"],
        "people": row["people"],
        "joined_on": row["joined_on"],
        "expires_on": row["expires_on"],
        "life": row["expires_on"] is None,
        "status": row["status"],
        "in_date": row["status"] == "active" and not expired,
        "gift_aid": bool(row["gift_aid"]),
    }


def get_member(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "members", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such member: {ref!r}")
    return row


def _next_member_code(store: Store) -> str:
    row = store.one("SELECT COUNT(*) AS n FROM members")
    n = int(row["n"]) + 1 if row else 1
    while store.one("SELECT id FROM members WHERE code = ?", (f"M{n:04d}",)):
        n += 1
    return f"M{n:04d}"


def join(
    store: Store,
    actor: str | None,
    *,
    name: str,
    type_ref: str | int,
    email: str = "",
    people: int = 1,
    gift_aid: bool = False,
    on: date | None = None,
    code: str | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    name = require_text(name, what="member name", max_len=120)
    email = email.strip()
    if email and not _EMAIL_RE.match(email):
        raise ValidationError(f"invalid email: {email!r}")
    require_int_range(people, what="people", low=1, high=20)
    on = on or date.today()
    with store.write():
        mtype = get_type(store, type_ref)
        if mtype["status"] != "active":
            raise ConflictError(f"membership type {mtype['code']} is retired")
        if people > mtype["max_people"]:
            raise ValidationError(
                f"{mtype['code']} covers at most {mtype['max_people']} people,"
                f" not {people}"
            )
        member_code = (
            normalize_code(code, what="member code")
            if code
            else _next_member_code(store)
        )
        if store.one("SELECT id FROM members WHERE code = ?", (member_code,)):
            raise ConflictError(f"member code {member_code} already exists")
        expires = (
            None
            if mtype["duration_months"] == 0
            else add_months(on, mtype["duration_months"])
        )
        member_id = store.execute(
            "INSERT INTO members (code, name, email, type_id, people, joined_on,"
            " expires_on, gift_aid, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                member_code,
                name,
                email,
                mtype["id"],
                people,
                on.isoformat(),
                expires.isoformat() if expires else None,
                int(gift_aid),
                now_iso(),
            ),
        )
        store.execute(
            "INSERT INTO member_payments (member_id, kind, amount_cents,"
            " period_from, period_to, on_date, created_at)"
            " VALUES (?, 'join', ?, ?, ?, ?, ?)",
            (
                member_id,
                mtype["price_cents"],
                on.isoformat(),
                expires.isoformat() if expires else None,
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "member.join",
            "member",
            member_id,
            {"code": member_code, "type": mtype["code"]},
        )
        return _member_view(store, get_member(store, member_id), on)


def renew(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        member = get_member(store, ref)
        if member["status"] == "cancelled":
            raise ConflictError(f"member {member['code']} is cancelled")
        if member["expires_on"] is None:
            raise ConflictError(f"member {member['code']} is a life member")
        mtype = get_type(store, member["type_id"])
        current_expiry = date.fromisoformat(member["expires_on"])
        # Early renewal extends from expiry; lapsed restarts from today.
        base = max(current_expiry, on)
        new_expiry = add_months(base, mtype["duration_months"])
        store.execute(
            "UPDATE members SET expires_on = ?, status = 'active' WHERE id = ?",
            (new_expiry.isoformat(), member["id"]),
        )
        store.execute(
            "INSERT INTO member_payments (member_id, kind, amount_cents,"
            " period_from, period_to, on_date, created_at)"
            " VALUES (?, 'renewal', ?, ?, ?, ?, ?)",
            (
                member["id"],
                mtype["price_cents"],
                base.isoformat(),
                new_expiry.isoformat(),
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "member.renew",
            "member",
            member["id"],
            {"expires_on": new_expiry.isoformat()},
        )
        return _member_view(store, get_member(store, member["id"]), on)


def cancel_member(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        member = get_member(store, ref)
        if member["status"] == "cancelled":
            raise ConflictError(f"member {member['code']} is already cancelled")
        store.execute(
            "UPDATE members SET status = 'cancelled' WHERE id = ?", (member["id"],)
        )
        store.audit(actor, "member.cancel", "member", member["id"], {})
        return _member_view(store, get_member(store, member["id"]), on)


def lapse_sweep(
    store: Store, actor: str | None, *, on: date | None = None
) -> dict[str, Any]:
    """Mark active members past expiry as lapsed (audited, explicit)."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        rows = store.all(
            "SELECT * FROM members WHERE status = 'active'"
            " AND expires_on IS NOT NULL AND expires_on < ? ORDER BY code",
            (on.isoformat(),),
        )
        for row in rows:
            store.execute(
                "UPDATE members SET status = 'lapsed' WHERE id = ?", (row["id"],)
            )
            store.audit(actor, "member.lapse", "member", row["id"], {})
        return {"lapsed": [r["code"] for r in rows], "count": len(rows)}


def list_members(
    store: Store,
    *,
    status: str | None = None,
    expiring_within_days: int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in ("active", "lapsed", "cancelled"):
        raise ValidationError(f"unknown member status: {status!r}")
    sql = "SELECT * FROM members WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if expiring_within_days is not None:
        require_int_range(expiring_within_days, what="days", low=0, high=3650)
        from datetime import timedelta

        sql += " AND status = 'active' AND expires_on IS NOT NULL"
        sql += " AND expires_on >= ? AND expires_on <= ?"
        params.append(on.isoformat())
        params.append((on + timedelta(days=expiring_within_days)).isoformat())
    sql += " ORDER BY code"
    return [_member_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_member(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _member_view(store, get_member(store, ref), on or date.today())


def record_donation(
    store: Store,
    actor: str | None,
    *,
    amount_cents: int,
    donor_name: str = "",
    member: str | int | None = None,
    purpose: str = "general",
    gift_aid: bool | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(amount_cents, what="amount cents", low=1, high=100_000_000)
    if purpose not in PURPOSES:
        raise ValidationError(f"purpose must be one of {PURPOSES}: {purpose!r}")
    on = on or date.today()
    with store.write():
        member_id: int | None = None
        if member is not None:
            row = get_member(store, member)
            member_id = row["id"]
            donor_name = donor_name.strip() or row["name"]
            # A member's declaration covers their donations unless
            # explicitly overridden for this one.
            if gift_aid is None:
                gift_aid = bool(row["gift_aid"])
        donor_name = require_text(donor_name, what="donor name", max_len=120)
        donation_id = store.execute(
            "INSERT INTO donations (member_id, donor_name, amount_cents, purpose,"
            " gift_aid, on_date, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                member_id,
                donor_name,
                amount_cents,
                purpose,
                int(bool(gift_aid)),
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "donation.record",
            "donation",
            donation_id,
            {"amount_cents": amount_cents, "purpose": purpose},
        )
        return {
            "id": donation_id,
            "donor_name": donor_name,
            "member_id": member_id,
            "amount_cents": amount_cents,
            "amount": format_money(amount_cents),
            "purpose": purpose,
            "gift_aid": bool(gift_aid),
            "gift_aid_reclaim_cents": (
                amount_cents * GIFT_AID_PERCENT // 100 if gift_aid else 0
            ),
            "on_date": on.isoformat(),
        }


def membership_report(
    store: Store, *, from_date: date, to_date: date, on: date | None = None
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    on = on or date.today()
    counts = store.all("SELECT status, COUNT(*) AS n FROM members GROUP BY status")
    by_status = {"active": 0, "lapsed": 0, "cancelled": 0}
    for row in counts:
        by_status[row["status"]] = int(row["n"])
    payments = store.one(
        "SELECT COALESCE(SUM(amount_cents), 0) AS cents, COUNT(*) AS n"
        " FROM member_payments WHERE on_date BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    donation_rows = store.all(
        "SELECT purpose, SUM(amount_cents) AS cents,"
        " SUM(CASE WHEN gift_aid THEN amount_cents ELSE 0 END) AS ga_cents,"
        " COUNT(*) AS n FROM donations WHERE on_date BETWEEN ? AND ?"
        " GROUP BY purpose ORDER BY purpose",
        (from_date.isoformat(), to_date.isoformat()),
    )
    donation_total = sum(int(r["cents"]) for r in donation_rows)
    gift_aid_base = sum(int(r["ga_cents"]) for r in donation_rows)
    reclaim = gift_aid_base * GIFT_AID_PERCENT // 100
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "members_by_status": by_status,
        "life_members": len([m for m in list_members(store, on=on) if m["life"]]),
        "expiring_30d": len(list_members(store, expiring_within_days=30, on=on)),
        "membership_income_cents": int(payments["cents"]) if payments else 0,
        "membership_income": format_money(int(payments["cents"]) if payments else 0),
        "donations_cents": donation_total,
        "donations": format_money(donation_total),
        "donations_by_purpose": [
            {
                "purpose": r["purpose"],
                "count": int(r["n"]),
                "amount_cents": int(r["cents"]),
            }
            for r in donation_rows
        ],
        "gift_aid_reclaim_cents": reclaim,
        "gift_aid_reclaim": format_money(reclaim),
    }
