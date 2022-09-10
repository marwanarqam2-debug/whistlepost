"""Lineside photography permits: briefed, paid, and section-specific.

Photographers lineside are a safety case, not a ticket sale.  Nobody
gets a permit without a safety briefing from an active member of the
railway, the briefing runs twelve months, and it must outlive the
permit it backs -- a season permit cannot lean on a briefing that
expires in March.  The permit names the sections it covers, snapshots
its fee (members in date pay a quarter less), and is only usable once
paid exactly.

The check is the point of the whole module: given a permit, a section
and a day, it answers with every reason the holder may not be there --
unpaid, cancelled, out of date, wrong section, briefing revoked or
expired, the section closed or under an engineering possession, or a
weather closure in force.  Cancelling refunds by notice: in full
before the first day, pro-rata for the unused tail of a season, and
nothing once a day permit's day has begun.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section
from .membership import add_months, get_member
from .mutations import require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import require_text

PERMIT_KINDS = ("day", "season")
PERMIT_STATUSES = ("pending", "active", "cancelled")
PAY_METHODS = ("card", "cash", "bank")
FEES_CENTS = {"day": 1500, "season": 6000}
MEMBER_DISCOUNT_PERCENT = 25
BRIEFING_MONTHS = 12
MAX_SEASON_DAYS = 366
EXPIRING_WINDOW_DAYS = 30


def get_briefing(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "safety_briefings", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such safety briefing: {ref!r}")
    return row


def get_permit(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "photo_permits", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such photo permit: {ref!r}")
    return row


def _briefing_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "holder_name": row["holder_name"],
        "contact": row["contact"] or None,
        "briefed_on": row["briefed_on"],
        "expires_on": row["expires_on"],
        "instructor": get_person(store, int(row["instructor_person_id"]))["code"],
        "status": row["status"],
        "revoke_reason": row["revoke_reason"] or None,
    }


def _permit_sections(store: Store, permit_id: int) -> list[str]:
    rows = store.all(
        "SELECT s.code AS code FROM permit_sections ps"
        " JOIN sections s ON s.id = ps.section_id"
        " WHERE ps.permit_id = ? ORDER BY s.code",
        (permit_id,),
    )
    return [str(r["code"]) for r in rows]


def _permit_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    briefing = get_briefing(store, int(row["briefing_id"]))
    member = None
    if row["member_id"] is not None:
        member = get_member(store, int(row["member_id"]))["code"]
    return {
        "id": row["id"],
        "code": row["code"],
        "holder_name": briefing["holder_name"],
        "briefing": briefing["code"],
        "member": member,
        "kind": row["kind"],
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "sections": _permit_sections(store, int(row["id"])),
        "fee_cents": row["fee_cents"],
        "status": row["status"],
        "paid_cents": row["paid_cents"],
        "paid_on": row["paid_on"],
        "paid_method": row["paid_method"] or None,
        "refund_cents": row["refund_cents"],
        "cancel_reason": row["cancel_reason"] or None,
    }


def record_briefing(
    store: Store,
    actor: str | None,
    *,
    holder_name: str,
    instructor_ref: str | int,
    briefed_on: date,
    contact: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    holder_name = require_text(holder_name, what="holder name", max_len=120)
    if briefed_on > (on or date.today()):
        raise ValidationError("a briefing cannot be recorded before it happens")
    expires = add_months(briefed_on, BRIEFING_MONTHS) - timedelta(days=1)
    with store.write():
        instructor = get_person(store, instructor_ref)
        if instructor["status"] != "active":
            raise ConflictError(
                f"instructor {instructor['code']} is {instructor['status']};"
                " briefings come from active railway people"
            )
        live = store.one(
            "SELECT code, expires_on FROM safety_briefings"
            " WHERE lower(holder_name) = lower(?) AND status = 'active'"
            " AND expires_on >= ?",
            (holder_name, briefed_on.isoformat()),
        )
        if live is not None:
            raise ConflictError(
                f"{holder_name} already holds briefing {live['code']}"
                f" until {live['expires_on']}; renew when it lapses"
            )
        code = next_code(store, "safety_briefings", "BRF")
        try:
            briefing_id = store.execute(
                "INSERT INTO safety_briefings (code, holder_name, contact,"
                " briefed_on, expires_on, instructor_person_id, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    holder_name,
                    contact.strip(),
                    briefed_on.isoformat(),
                    expires.isoformat(),
                    instructor["id"],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"safety briefing {code} already exists") from exc
        store.audit(
            actor, "permit.briefing", "safety_briefing", briefing_id, {"code": code}
        )
        return _briefing_view(store, get_briefing(store, briefing_id))


def revoke_briefing(
    store: Store, actor: str | None, ref: str | int, *, reason: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="revoke reason", max_len=300)
    with store.write():
        briefing = get_briefing(store, ref)
        if briefing["status"] == "revoked":
            raise ConflictError(f"briefing {briefing['code']} is already revoked")
        store.execute(
            "UPDATE safety_briefings SET status = 'revoked', revoke_reason = ?"
            " WHERE id = ?",
            (reason, briefing["id"]),
        )
        live = store.one(
            "SELECT COUNT(*) AS n FROM photo_permits WHERE briefing_id = ?"
            " AND status IN ('pending', 'active')",
            (briefing["id"],),
        )
        store.audit(
            actor,
            "permit.briefing_revoke",
            "safety_briefing",
            int(briefing["id"]),
            {"reason": reason, "live_permits": int(live["n"]) if live else 0},
        )
        return _briefing_view(store, get_briefing(store, int(briefing["id"])))


def list_briefings(store: Store) -> list[dict[str, Any]]:
    rows = store.all("SELECT * FROM safety_briefings ORDER BY expires_on, id")
    return [_briefing_view(store, row) for row in rows]


def _fee_cents(
    store: Store, kind: str, member: dict[str, Any] | None, valid_from: date
) -> int:
    fee = FEES_CENTS[kind]
    if member is None:
        return fee
    in_date = member["status"] == "active" and (
        member["expires_on"] is None
        or str(member["expires_on"]) >= valid_from.isoformat()
    )
    if not in_date:
        raise ConflictError(
            f"member {member['code']} is not in date on"
            f" {valid_from.isoformat()}; no member rate"
        )
    return fee - (fee * MEMBER_DISCOUNT_PERCENT) // 100


def issue_permit(
    store: Store,
    actor: str | None,
    *,
    briefing_ref: str | int,
    kind: str,
    valid_from: date,
    valid_to: date | None = None,
    section_refs: list[str | int],
    member_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in PERMIT_KINDS:
        raise ValidationError(f"unknown permit kind: {kind!r}")
    if kind == "day":
        if valid_to is not None and valid_to != valid_from:
            raise ValidationError("a day permit covers exactly one day")
        valid_to = valid_from
    else:
        if valid_to is None:
            raise ValidationError("a season permit needs --to")
        if valid_to < valid_from:
            raise ValidationError("permit end is before its start")
        if (valid_to - valid_from).days + 1 > MAX_SEASON_DAYS:
            raise ValidationError("a season permit spans at most a year")
    if not section_refs:
        raise ValidationError("a permit must name at least one section")
    with store.write():
        briefing = get_briefing(store, briefing_ref)
        if briefing["status"] != "active":
            raise ConflictError(
                f"briefing {briefing['code']} is revoked; no permit can lean on it"
            )
        if str(briefing["expires_on"]) < valid_to.isoformat():
            raise ConflictError(
                f"briefing {briefing['code']} expires {briefing['expires_on']}"
                f" before the permit ends {valid_to.isoformat()};"
                " re-brief first"
            )
        if str(briefing["briefed_on"]) > valid_from.isoformat():
            raise ValidationError("the permit starts before the holder was briefed")
        sections = []
        seen: set[int] = set()
        for ref in section_refs:
            section = get_section(store, ref)
            if int(section["id"]) in seen:
                raise ValidationError(f"section {section['code']} named twice")
            seen.add(int(section["id"]))
            if section["status"] == "closed":
                raise ConflictError(
                    f"section {section['code']} is closed; no lineside access"
                )
            sections.append(section)
        member = get_member(store, member_ref) if member_ref is not None else None
        fee = _fee_cents(store, kind, member, valid_from)
        overlap = store.one(
            "SELECT p.code FROM photo_permits p"
            " WHERE p.briefing_id = ? AND p.status IN ('pending', 'active')"
            " AND p.valid_from <= ? AND p.valid_to >= ?",
            (briefing["id"], valid_to.isoformat(), valid_from.isoformat()),
        )
        if overlap is not None:
            raise ConflictError(
                f"{briefing['holder_name']} already holds permit"
                f" {overlap['code']} across those dates"
            )
        code = next_code(store, "photo_permits", "PHO")
        try:
            permit_id = store.execute(
                "INSERT INTO photo_permits (code, briefing_id, member_id,"
                " kind, valid_from, valid_to, fee_cents, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    briefing["id"],
                    member["id"] if member else None,
                    kind,
                    valid_from.isoformat(),
                    valid_to.isoformat(),
                    fee,
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(f"photo permit {code} already exists") from exc
        for section in sections:
            store.execute(
                "INSERT INTO permit_sections (permit_id, section_id)" " VALUES (?, ?)",
                (permit_id, section["id"]),
            )
        store.audit(
            actor,
            "permit.issue",
            "photo_permit",
            permit_id,
            {"code": code, "kind": kind, "fee_cents": fee},
        )
        return _permit_view(store, get_permit(store, permit_id))


def pay_permit(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str = "card",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if method not in PAY_METHODS:
        raise ValidationError(f"unknown payment method: {method!r}")
    paid_on = on or date.today()
    with store.write():
        permit = get_permit(store, ref)
        if permit["status"] != "pending":
            raise ConflictError(
                f"permit {permit['code']} is {permit['status']};"
                " only a pending permit can be paid"
            )
        if amount_cents != int(permit["fee_cents"]):
            raise ValidationError(
                f"permit {permit['code']} costs {permit['fee_cents']} cents;"
                f" {amount_cents} is not exact payment"
            )
        if paid_on.isoformat() > str(permit["valid_to"]):
            raise ValidationError("the permit has already run out; paying is pointless")
        store.execute(
            "UPDATE photo_permits SET status = 'active', paid_cents = ?,"
            " paid_on = ?, paid_method = ? WHERE id = ?",
            (amount_cents, paid_on.isoformat(), method, permit["id"]),
        )
        store.audit(
            actor,
            "permit.pay",
            "photo_permit",
            int(permit["id"]),
            {"amount_cents": amount_cents, "method": method},
        )
        return _permit_view(store, get_permit(store, int(permit["id"])))


def cancel_permit(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    cancelled_on = on or date.today()
    with store.write():
        permit = get_permit(store, ref)
        if permit["status"] == "cancelled":
            raise ConflictError(f"permit {permit['code']} is already cancelled")
        refund = 0
        if permit["paid_cents"] is not None:
            start = date.fromisoformat(str(permit["valid_from"]))
            end = date.fromisoformat(str(permit["valid_to"]))
            if cancelled_on < start:
                refund = int(permit["paid_cents"])
            elif permit["kind"] == "season" and cancelled_on <= end:
                total_days = (end - start).days + 1
                unused_days = (end - cancelled_on).days
                refund = int(permit["paid_cents"]) * unused_days // total_days
        store.execute(
            "UPDATE photo_permits SET status = 'cancelled',"
            " refund_cents = ?, cancel_reason = ? WHERE id = ?",
            (refund, reason, permit["id"]),
        )
        store.audit(
            actor,
            "permit.cancel",
            "photo_permit",
            int(permit["id"]),
            {"reason": reason, "refund_cents": refund},
        )
        return _permit_view(store, get_permit(store, int(permit["id"])))


def check_permit(
    store: Store, ref: str | int, *, section_ref: str | int, on: date
) -> dict[str, Any]:
    """Every reason the holder may not be lineside there that day."""
    permit = get_permit(store, ref)
    section = get_section(store, section_ref)
    briefing = get_briefing(store, int(permit["briefing_id"]))
    problems: list[str] = []
    if permit["status"] == "pending":
        problems.append(f"permit {permit['code']} is unpaid")
    if permit["status"] == "cancelled":
        problems.append(f"permit {permit['code']} was cancelled")
    if not str(permit["valid_from"]) <= on.isoformat() <= str(permit["valid_to"]):
        problems.append(
            f"permit runs {permit['valid_from']} to {permit['valid_to']},"
            f" not {on.isoformat()}"
        )
    if section["code"] not in _permit_sections(store, int(permit["id"])):
        problems.append(f"permit does not cover section {section['code']}")
    if briefing["status"] == "revoked":
        problems.append(
            f"safety briefing {briefing['code']} was revoked:"
            f" {briefing['revoke_reason']}"
        )
    elif str(briefing["expires_on"]) < on.isoformat():
        problems.append(
            f"safety briefing {briefing['code']} expired {briefing['expires_on']}"
        )
    if section["status"] == "closed":
        problems.append(f"section {section['code']} is closed")
    possession = store.one(
        "SELECT reason FROM possessions WHERE section_id = ?"
        " AND possession_date = ? AND status IN ('planned', 'active')",
        (section["id"], on.isoformat()),
    )
    if possession is not None:
        problems.append(
            f"section {section['code']} is under an engineering possession"
            f" that day ({possession['reason']})"
        )
    closure = store.one(
        "SELECT cause FROM weather_restrictions WHERE section_id = ?"
        " AND kind = 'closure' AND status = 'imposed'"
        " AND starts_on <= ? AND ends_on >= ?",
        (section["id"], on.isoformat(), on.isoformat()),
    )
    if closure is not None:
        problems.append(
            f"section {section['code']} is closed by weather ({closure['cause']})"
        )
    return {
        "permit": permit["code"],
        "holder_name": briefing["holder_name"],
        "section": section["code"],
        "on": on.isoformat(),
        "allowed": not problems,
        "problems": problems,
    }


def list_permits(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in PERMIT_STATUSES:
        raise ValidationError(f"unknown permit status: {status!r}")
    if status is None:
        rows = store.all("SELECT * FROM photo_permits ORDER BY valid_from, id")
    else:
        rows = store.all(
            "SELECT * FROM photo_permits WHERE status = ?" " ORDER BY valid_from, id",
            (status,),
        )
    return [_permit_view(store, row) for row in rows]


def show_permit(store: Store, ref: str | int) -> dict[str, Any]:
    return _permit_view(store, get_permit(store, ref))


def permits_expiring(
    store: Store, *, on: date, within_days: int = EXPIRING_WINDOW_DAYS
) -> dict[str, Any]:
    """Briefings and live permits running out: the renewal chase list."""
    horizon = (on + timedelta(days=within_days)).isoformat()
    briefings = store.all(
        "SELECT * FROM safety_briefings WHERE status = 'active'"
        " AND expires_on BETWEEN ? AND ? ORDER BY expires_on, id",
        (on.isoformat(), horizon),
    )
    permits = store.all(
        "SELECT * FROM photo_permits WHERE status = 'active'"
        " AND valid_to BETWEEN ? AND ? ORDER BY valid_to, id",
        (on.isoformat(), horizon),
    )
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "briefings_expiring": [_briefing_view(store, r) for r in briefings],
        "permits_expiring": [_permit_view(store, r) for r in permits],
    }


def permit_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM photo_permits WHERE valid_from BETWEEN ? AND ?"
        " ORDER BY valid_from, id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_kind: dict[str, dict[str, Any]] = {}
    for row in rows:
        bucket = by_kind.setdefault(
            str(row["kind"]),
            {
                "kind": row["kind"],
                "permits": 0,
                "fees_cents": 0,
                "refunds_cents": 0,
                "member_permits": 0,
            },
        )
        bucket["permits"] += 1
        if row["paid_cents"] is not None:
            bucket["fees_cents"] += int(row["paid_cents"])
        bucket["refunds_cents"] += int(row["refund_cents"])
        if row["member_id"] is not None:
            bucket["member_permits"] += 1
    briefings = store.one(
        "SELECT COUNT(*) AS n FROM safety_briefings"
        " WHERE briefed_on BETWEEN ? AND ?",
        (from_date.isoformat(), to_date.isoformat()),
    )
    revoked = store.one(
        "SELECT COUNT(*) AS n FROM safety_briefings WHERE status = 'revoked'"
    )
    sections = store.all(
        "SELECT s.code AS section, COUNT(*) AS permits FROM permit_sections ps"
        " JOIN sections s ON s.id = ps.section_id"
        " JOIN photo_permits p ON p.id = ps.permit_id"
        " WHERE p.valid_from BETWEEN ? AND ? AND p.status <> 'cancelled'"
        " GROUP BY s.code ORDER BY permits DESC, s.code",
        (from_date.isoformat(), to_date.isoformat()),
    )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "permits": len(rows),
        "by_kind": [by_kind[k] for k in PERMIT_KINDS if k in by_kind],
        "fees_cents": sum(b["fees_cents"] for b in by_kind.values()),
        "refunds_cents": sum(b["refunds_cents"] for b in by_kind.values()),
        "briefings_given": int(briefings["n"]) if briefings else 0,
        "briefings_revoked": int(revoked["n"]) if revoked else 0,
        "sections_covered": [
            {"section": r["section"], "permits": r["permits"]} for r in sections
        ],
    }
