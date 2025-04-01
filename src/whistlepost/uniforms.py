"""Period uniform: the dress the public sees, issued against a deposit.

PPE keeps people safe; this module keeps them looking like 1957.
The catalogue is one row per kind and size -- a guard's jacket in
42R is a different shelf from the same jacket in 44R -- carrying
its replacement cost, the deposit asked for it, what a clean costs
and how many days the laundry keeps it.  Stock is a single owned
quantity per garment, and everything else is derived: what is out
on issue, what is in the laundry and what has been written off
all come off the shelf count, so the shelf can never disagree
with the issue book.

Dress follows the job.  A footplate coat goes to a driver or
fireman, a signal-box coat to a signalman, station dress to the
people the public meets; a tie, trousers and an overcoat go to
anyone.  The check reads the person's competencies in date on
the day of issue, and again on an exchange, because a ticket can
lapse while the jacket is in the wardrobe.  One open issue per
kind per person: a second jacket is an exchange, not a second
issue, and nobody with an unpaid damage charge is issued more
until it is settled.  Suspended and departed people are issued
nothing, but a return is always accepted -- least of all from
someone who has left still holding the railway's clothes, whom
the due list names until the garments come back.

Money is staged against the deposit.  The deposit (half the
replacement cost unless the catalogue says otherwise) is paid in
instalments against the issue; on return, damage is charged at
half the replacement cost and loss at the whole of it unless the
clerk names a figure, never above replacement.  The refund is
the deposit paid less the charge; a charge beyond the deposit is
owed and paid down like any other balance.  Returned garments
are not reissued off the counter: good, worn and repairable
damaged dress goes to the laundry at the catalogue cleaning cost
and only comes back to the shelf when collected on or after its
ready date.  Lost and beyond-repair garments are written off
where they stand, as is shelf stock the moths have finished.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso, parse_stored_date
from .values import require_choice, require_int_range, require_text

KINDS = (
    "jacket",
    "trousers",
    "skirt",
    "waistcoat",
    "cap",
    "tie",
    "blouse",
    "overcoat",
    "footplate_coat",
    "signal_box_coat",
)
# Who may be issued each kind, by competency held in date.  None
# means any active person: the railway does not ration ties.
_STATION_DRESS = ("station_master", "guard", "ticket_inspector")
KIND_ROLES: dict[str, tuple[str, ...] | None] = {
    "jacket": _STATION_DRESS,
    "trousers": None,
    "skirt": _STATION_DRESS,
    "waistcoat": _STATION_DRESS,
    "cap": (
        "station_master",
        "guard",
        "ticket_inspector",
        "signalman",
        "driver",
        "fireman",
    ),
    "tie": None,
    "blouse": _STATION_DRESS,
    "overcoat": None,
    "footplate_coat": ("driver", "fireman"),
    "signal_box_coat": ("signalman",),
}
GRADES = ("new", "good", "worn")
GARMENT_STATUSES = ("active", "retired")
RETURN_CONDITIONS = ("good", "worn", "damaged", "lost")
ISSUE_STATUSES = ("issued", "returned", "exchanged", "lost")
LAUNDRY_STATUSES = ("in_laundry", "collected")
PAYMENT_METHODS = ("cash", "card", "transfer", "voucher")
LOAN_DAYS = 364
_SIZE_RE = re.compile(r"^[A-Z0-9][A-Z0-9/-]{0,11}$")


def _half(cents: int) -> int:
    return -(-cents // 2)


def get_garment(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "uniform_garments", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such uniform garment: {ref!r}")
    return row


def get_issue(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "uniform_issues", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such uniform issue: {ref!r}")
    return row


def get_laundry(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "uniform_laundry", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such laundry bundle: {ref!r}")
    return row


def _counts(store: Store, garment_id: int) -> tuple[int, int]:
    """(out on issue, in the laundry) for one garment row."""
    issued = store.one(
        "SELECT COUNT(*) AS n FROM uniform_issues"
        " WHERE garment_id = ? AND status = 'issued'",
        (garment_id,),
    )
    laundry = store.one(
        "SELECT COUNT(*) AS n FROM uniform_laundry"
        " WHERE garment_id = ? AND status = 'in_laundry'",
        (garment_id,),
    )
    return (int(issued["n"]) if issued else 0, int(laundry["n"]) if laundry else 0)


def _available(store: Store, garment: dict[str, Any]) -> int:
    issued, laundry = _counts(store, int(garment["id"]))
    return (
        int(garment["stock_qty"]) - issued - laundry - int(garment["written_off_qty"])
    )


def _garment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    issued, laundry = _counts(store, int(row["id"]))
    available = int(row["stock_qty"]) - issued - laundry - int(row["written_off_qty"])
    roles = KIND_ROLES[str(row["kind"])]
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "size": row["size"],
        "description": row["description"],
        "grade": row["grade"],
        "roles": list(roles) if roles is not None else None,
        "replacement_cost_cents": row["replacement_cost_cents"],
        "deposit_cents": row["deposit_cents"],
        "cleaning_cost_cents": row["cleaning_cost_cents"],
        "cleaning_days": row["cleaning_days"],
        "stock_qty": row["stock_qty"],
        "issued": issued,
        "in_laundry": laundry,
        "written_off": row["written_off_qty"],
        "available": available,
        "reorder_level": row["reorder_level"],
        "low_stock": row["status"] == "active"
        and available <= int(row["reorder_level"]),
        "status": row["status"],
    }


def _charge_owed(row: dict[str, Any]) -> int:
    """Charge still owed once the deposit held is set against it."""
    return max(
        0,
        int(row["charge_cents"])
        - int(row["deposit_paid_cents"])
        - int(row["charge_paid_cents"]),
    )


def _issue_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    garment = get_garment(store, int(row["garment_id"]))
    person = get_person(store, int(row["person_id"]))
    issued_on = parse_stored_date(row["issued_on"])
    due_back = parse_stored_date(row["due_back_on"])
    open_issue = row["status"] == "issued"
    return {
        "id": row["id"],
        "code": row["code"],
        "garment": garment["code"],
        "kind": garment["kind"],
        "size": garment["size"],
        "person": person["code"],
        "person_name": person["name"],
        "person_status": person["status"],
        "issued_on": row["issued_on"],
        "due_back_on": row["due_back_on"],
        "returned_on": row["returned_on"],
        "condition_out": row["condition_out"],
        "condition_in": row["condition_in"],
        "deposit_due_cents": row["deposit_due_cents"],
        "deposit_paid_cents": row["deposit_paid_cents"],
        "deposit_outstanding_cents": (
            int(row["deposit_due_cents"]) - int(row["deposit_paid_cents"])
            if open_issue
            else 0
        ),
        "charge_cents": row["charge_cents"],
        "charge_paid_cents": row["charge_paid_cents"],
        "charge_outstanding_cents": _charge_owed(row),
        "refund_cents": row["refund_cents"],
        "replacement_cost_cents": garment["replacement_cost_cents"],
        "status": row["status"],
        "days_out": (
            (on if open_issue else parse_stored_date(row["returned_on"])) - issued_on
        ).days,
        "overdue": open_issue and due_back < on,
        "days_overdue": max(0, (on - due_back).days) if open_issue else 0,
        "note": row["note"],
    }


def _laundry_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    garment = get_garment(store, int(row["garment_id"]))
    issue_code = None
    if row["issue_id"] is not None:
        issue_code = get_issue(store, int(row["issue_id"]))["code"]
    ready_on = parse_stored_date(row["ready_on"])
    return {
        "id": row["id"],
        "code": row["code"],
        "garment": garment["code"],
        "kind": garment["kind"],
        "size": garment["size"],
        "issue": issue_code,
        "sent_on": row["sent_on"],
        "ready_on": row["ready_on"],
        "collected_on": row["collected_on"],
        "cost_cents": row["cost_cents"],
        "status": row["status"],
        "ready": row["status"] == "in_laundry" and ready_on <= on,
    }


def _person_charges_owed(store: Store, person_id: int) -> int:
    rows = store.all(
        "SELECT * FROM uniform_issues WHERE person_id = ? AND status <> 'issued'",
        (person_id,),
    )
    return sum(_charge_owed(r) for r in rows)


def _check_role(store: Store, person: dict[str, Any], kind: str, on: date) -> None:
    """The person holds a competency this kind is issued to, in date."""
    roles = KIND_ROLES[kind]
    if roles is None:
        return
    marks = ", ".join("?" for _ in roles)
    rows = store.all(
        f"SELECT role, expires_on FROM competencies"  # noqa: S608
        f" WHERE person_id = ? AND role IN ({marks})",
        (person["id"], *roles),
    )
    if not rows:
        raise ConflictError(
            f"{person['code']} holds none of the roles a {kind} is issued"
            f" to ({', '.join(roles)})"
        )
    latest = max(str(r["expires_on"]) for r in rows)
    if latest < on.isoformat():
        raise ConflictError(
            f"{person['code']}'s competency for a {kind} expired {latest}"
        )


def _check_can_take(store: Store, person: dict[str, Any], kind: str, on: date) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}, not active;"
            " no uniform is issued"
        )
    _check_role(store, person, kind, on)
    owed = _person_charges_owed(store, int(person["id"]))
    if owed:
        raise ConflictError(
            f"{person['code']} owes {owed} cents in uniform charges;"
            " settle before another issue"
        )
    held = store.one(
        "SELECT i.code AS code FROM uniform_issues i"
        " JOIN uniform_garments g ON g.id = i.garment_id"
        " WHERE i.person_id = ? AND i.status = 'issued' AND g.kind = ?",
        (person["id"], kind),
    )
    if held is not None:
        raise ConflictError(
            f"{person['code']} already holds {held['code']} ({kind});"
            " exchange it instead"
        )


def _check_shelf(store: Store, garment: dict[str, Any]) -> None:
    if garment["status"] != "active":
        raise ConflictError(f"{garment['code']} is retired from the catalogue")
    if _available(store, garment) < 1:
        issued, laundry = _counts(store, int(garment["id"]))
        raise ConflictError(
            f"no {garment['kind']} size {garment['size']} on the shelf"
            f" (stock {garment['stock_qty']}, issued {issued},"
            f" in laundry {laundry}, written off {garment['written_off_qty']})"
        )


def _send_to_laundry(
    store: Store,
    garment: dict[str, Any],
    issue_id: int | None,
    on: date,
) -> dict[str, Any]:
    code = next_code(store, "uniform_laundry", "LAUN")
    ready = on + timedelta(days=int(garment["cleaning_days"]))
    laundry_id = store.execute(
        "INSERT INTO uniform_laundry (code, garment_id, issue_id, sent_on,"
        " ready_on, cost_cents, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, 'in_laundry', ?)",
        (
            code,
            garment["id"],
            issue_id,
            on.isoformat(),
            ready.isoformat(),
            garment["cleaning_cost_cents"],
            now_iso(),
        ),
    )
    return get_laundry(store, laundry_id)


def _assess_charge(
    garment: dict[str, Any], condition: str, charge_cents: int | None
) -> int:
    replacement = int(garment["replacement_cost_cents"])
    if condition in ("good", "worn"):
        if charge_cents:
            raise ValidationError(f"a {condition} return carries no charge")
        return 0
    if charge_cents is None:
        return replacement if condition == "lost" else _half(replacement)
    require_int_range(charge_cents, what="charge", low=0, high=10**9)
    if charge_cents > replacement:
        raise ValidationError(f"charge exceeds the {replacement}-cent replacement cost")
    return charge_cents


def _close_issue(
    store: Store,
    row: dict[str, Any],
    garment: dict[str, Any],
    *,
    status: str,
    condition: str,
    charge: int,
    refund: int,
    beyond_repair: bool,
    on: date,
) -> dict[str, Any] | None:
    """Close an issue; returns the laundry row if the garment goes there."""
    store.execute(
        "UPDATE uniform_issues SET status = ?, condition_in = ?,"
        " returned_on = ?, charge_cents = ?, refund_cents = ? WHERE id = ?",
        (status, condition, on.isoformat(), charge, refund, row["id"]),
    )
    if condition == "lost" or beyond_repair:
        store.execute(
            "UPDATE uniform_garments SET written_off_qty = written_off_qty + 1"
            " WHERE id = ?",
            (garment["id"],),
        )
        return None
    return _send_to_laundry(store, garment, int(row["id"]), on)


def add_garment(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    size: str,
    replacement_cost_cents: int,
    deposit_cents: int | None = None,
    cleaning_cost_cents: int = 0,
    cleaning_days: int = 3,
    stock_qty: int = 0,
    grade: str = "good",
    reorder_level: int = 1,
    description: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    kind = require_choice(kind, KINDS, "kind")
    grade = require_choice(grade, GRADES, "grade")
    size = require_text(size, what="size", max_len=12).upper()
    if not _SIZE_RE.match(size):
        raise ValidationError(f"invalid size: {size!r} (e.g. 42R, M, OS)")
    description = description.strip()[:200]
    require_int_range(
        replacement_cost_cents, what="replacement cost", low=1, high=10**9
    )
    deposit = _half(replacement_cost_cents) if deposit_cents is None else deposit_cents
    require_int_range(deposit, what="deposit", low=0, high=10**9)
    if deposit > replacement_cost_cents:
        raise ValidationError("the deposit cannot exceed the replacement cost")
    require_int_range(cleaning_cost_cents, what="cleaning cost", low=0, high=10**9)
    require_int_range(cleaning_days, what="cleaning days", low=0, high=60)
    require_int_range(stock_qty, what="stock", low=0, high=100000)
    require_int_range(reorder_level, what="reorder level", low=0, high=100000)
    with store.write():
        existing = store.one(
            "SELECT code FROM uniform_garments"
            " WHERE kind = ? AND size = ? AND status = 'active'",
            (kind, size),
        )
        if existing is not None:
            raise ConflictError(
                f"a {kind} in size {size} is already catalogued"
                f" as {existing['code']}"
            )
        code = next_code(store, "uniform_garments", "UNIF")
        garment_id = store.execute(
            "INSERT INTO uniform_garments (code, kind, size, description,"
            " grade, replacement_cost_cents, deposit_cents,"
            " cleaning_cost_cents, cleaning_days, stock_qty, reorder_level,"
            " status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                kind,
                size,
                description,
                grade,
                replacement_cost_cents,
                deposit,
                cleaning_cost_cents,
                cleaning_days,
                stock_qty,
                reorder_level,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "uniform.add_garment",
            "uniform_garment",
            garment_id,
            {"code": code, "kind": kind, "size": size, "stock_qty": stock_qty},
        )
        return _garment_view(store, get_garment(store, garment_id))


def receive_stock(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    quantity: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(quantity, what="quantity", low=1, high=100000)
    with store.write():
        garment = get_garment(store, ref)
        if garment["status"] != "active":
            raise ConflictError(f"{garment['code']} is retired from the catalogue")
        store.execute(
            "UPDATE uniform_garments SET stock_qty = stock_qty + ? WHERE id = ?",
            (quantity, garment["id"]),
        )
        store.audit(
            actor,
            "uniform.receive",
            "uniform_garment",
            int(garment["id"]),
            {"code": garment["code"], "quantity": quantity},
        )
        return _garment_view(store, get_garment(store, int(garment["id"])))


def retire_garment(
    store: Store, actor: str | None, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        garment = get_garment(store, ref)
        if garment["status"] != "active":
            raise ConflictError(f"{garment['code']} is already retired")
        issued, laundry = _counts(store, int(garment["id"]))
        if issued or laundry:
            raise ConflictError(
                f"{garment['code']} still has {issued} on issue and"
                f" {laundry} in the laundry; retire it when they are back"
            )
        store.execute(
            "UPDATE uniform_garments SET status = 'retired' WHERE id = ?",
            (garment["id"],),
        )
        store.audit(
            actor,
            "uniform.retire",
            "uniform_garment",
            int(garment["id"]),
            {"code": garment["code"]},
        )
        return _garment_view(store, get_garment(store, int(garment["id"])))


def write_off(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    quantity: int = 1,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Shelf stock the moths have finished: off the shelf for good."""
    actor = require_actor(actor)
    reason = require_text(reason, what="write-off reason", max_len=300)
    require_int_range(quantity, what="quantity", low=1, high=100000)
    with store.write():
        garment = get_garment(store, ref)
        available = _available(store, garment)
        if quantity > available:
            raise ConflictError(
                f"only {available} of {garment['code']} on the shelf" " to write off"
            )
        store.execute(
            "UPDATE uniform_garments"
            " SET written_off_qty = written_off_qty + ? WHERE id = ?",
            (quantity, garment["id"]),
        )
        store.audit(
            actor,
            "uniform.write_off",
            "uniform_garment",
            int(garment["id"]),
            {"code": garment["code"], "quantity": quantity, "reason": reason},
        )
        return _garment_view(store, get_garment(store, int(garment["id"])))


def issue(
    store: Store,
    actor: str | None,
    garment_ref: str | int,
    person_ref: str | int,
    *,
    due_back_on: date | None = None,
    note: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    due_back = due_back_on or (on + timedelta(days=LOAN_DAYS))
    if due_back <= on:
        raise ValidationError("a uniform is due back after it is issued")
    note = note.strip()[:300]
    with store.write():
        garment = get_garment(store, garment_ref)
        person = get_person(store, person_ref)
        _check_shelf(store, garment)
        _check_can_take(store, person, str(garment["kind"]), on)
        code = next_code(store, "uniform_issues", "UNIS")
        issue_id = store.execute(
            "INSERT INTO uniform_issues (code, garment_id, person_id,"
            " issued_on, due_back_on, condition_out, deposit_due_cents,"
            " status, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'issued', ?, ?)",
            (
                code,
                garment["id"],
                person["id"],
                on.isoformat(),
                due_back.isoformat(),
                garment["grade"],
                garment["deposit_cents"],
                note,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "uniform.issue",
            "uniform_issue",
            issue_id,
            {
                "code": code,
                "garment": garment["code"],
                "person": person["code"],
                "deposit_due_cents": garment["deposit_cents"],
            },
        )
        return _issue_view(store, get_issue(store, issue_id), on)


def pay(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    amount_cents: int,
    method: str = "card",
    on: date | None = None,
) -> dict[str, Any]:
    """Money in: the deposit while issued, the charge once closed."""
    actor = require_actor(actor)
    on = on or date.today()
    method = require_choice(method, PAYMENT_METHODS, "method")
    require_int_range(amount_cents, what="payment", low=1, high=10**9)
    with store.write():
        row = get_issue(store, ref)
        if row["status"] == "issued":
            kind = "deposit"
            owed = int(row["deposit_due_cents"]) - int(row["deposit_paid_cents"])
            column = "deposit_paid_cents"
        else:
            kind = "charge"
            owed = _charge_owed(row)
            column = "charge_paid_cents"
        if owed <= 0:
            raise ConflictError(f"{row['code']} has no {kind} outstanding")
        if amount_cents > owed:
            raise ConflictError(
                f"{row['code']} owes {owed} cents of {kind};"
                f" {amount_cents} overpays it"
            )
        store.execute(
            "INSERT INTO uniform_payments (issue_id, kind, amount_cents,"
            " method, paid_on, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (row["id"], kind, amount_cents, method, on.isoformat(), now_iso()),
        )
        store.execute(
            f"UPDATE uniform_issues SET {column} = {column} + ?"  # noqa: S608
            " WHERE id = ?",
            (amount_cents, row["id"]),
        )
        store.audit(
            actor,
            "uniform.pay",
            "uniform_issue",
            int(row["id"]),
            {"code": row["code"], "kind": kind, "amount_cents": amount_cents},
        )
        return _issue_view(store, get_issue(store, int(row["id"])), on)


def return_issue(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    condition: str = "good",
    charge_cents: int | None = None,
    beyond_repair: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    """Take a garment back (or write it off as lost) and settle up.

    Always accepted, even from someone who has left: the point is
    getting the railway's clothes back.  The refund is the deposit
    paid less any damage or loss charge.
    """
    actor = require_actor(actor)
    on = on or date.today()
    condition = require_choice(condition, RETURN_CONDITIONS, "condition")
    if beyond_repair and condition != "damaged":
        raise ValidationError("only a damaged return can be beyond repair")
    with store.write():
        row = get_issue(store, ref)
        if row["status"] != "issued":
            raise ConflictError(f"{row['code']} is {row['status']}, not issued")
        if on < parse_stored_date(row["issued_on"]):
            raise ValidationError("a uniform cannot come back before it went out")
        garment = get_garment(store, int(row["garment_id"]))
        charge = _assess_charge(garment, condition, charge_cents)
        refund = max(0, int(row["deposit_paid_cents"]) - charge)
        laundry = _close_issue(
            store,
            row,
            garment,
            status="lost" if condition == "lost" else "returned",
            condition=condition,
            charge=charge,
            refund=refund,
            beyond_repair=beyond_repair,
            on=on,
        )
        store.audit(
            actor,
            "uniform.return",
            "uniform_issue",
            int(row["id"]),
            {
                "code": row["code"],
                "condition": condition,
                "charge_cents": charge,
                "refund_cents": refund,
            },
        )
        view = _issue_view(store, get_issue(store, int(row["id"])), on)
        view["laundry"] = laundry["code"] if laundry else None
        view["laundry_ready_on"] = laundry["ready_on"] if laundry else None
        return view


def exchange(
    store: Store,
    actor: str | None,
    ref: str | int,
    new_garment_ref: str | int,
    *,
    condition: str = "good",
    charge_cents: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Swap size: the old garment goes to laundry, the deposit moves.

    The deposit held, less any damage charge on the old garment,
    carries to the new issue; anything above the new deposit is
    refunded on the spot and any shortfall stays owing on the new
    issue.  A charge beyond the deposit must be settled first --
    an exchange is not a way to walk away from one.
    """
    actor = require_actor(actor)
    on = on or date.today()
    condition = require_choice(condition, RETURN_CONDITIONS, "condition")
    if condition == "lost":
        raise ValidationError("a lost garment cannot be exchanged; return it as lost")
    with store.write():
        row = get_issue(store, ref)
        if row["status"] != "issued":
            raise ConflictError(f"{row['code']} is {row['status']}, not issued")
        if on < parse_stored_date(row["issued_on"]):
            raise ValidationError("a uniform cannot come back before it went out")
        garment = get_garment(store, int(row["garment_id"]))
        new_garment = get_garment(store, new_garment_ref)
        if int(new_garment["id"]) == int(garment["id"]):
            raise ValidationError("that is the garment already held")
        if new_garment["kind"] != garment["kind"]:
            raise ValidationError(
                f"an exchange swaps size, not kind ({garment['kind']}"
                f" for {new_garment['kind']})"
            )
        person = get_person(store, int(row["person_id"]))
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " no uniform is issued"
            )
        _check_role(store, person, str(new_garment["kind"]), on)
        _check_shelf(store, new_garment)
        charge = _assess_charge(garment, condition, charge_cents)
        net = int(row["deposit_paid_cents"]) - charge
        if net < 0:
            raise ConflictError(
                f"the {-net}-cent charge beyond the deposit held on"
                f" {row['code']} must be settled before an exchange"
            )
        new_due = int(new_garment["deposit_cents"])
        carried = min(net, new_due)
        refund = net - carried
        laundry = _close_issue(
            store,
            row,
            garment,
            status="exchanged",
            condition=condition,
            charge=charge,
            refund=refund,
            beyond_repair=False,
            on=on,
        )
        code = next_code(store, "uniform_issues", "UNIS")
        issue_id = store.execute(
            "INSERT INTO uniform_issues (code, garment_id, person_id,"
            " issued_on, due_back_on, condition_out, deposit_due_cents,"
            " deposit_paid_cents, status, note, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'issued', ?, ?)",
            (
                code,
                new_garment["id"],
                person["id"],
                on.isoformat(),
                (on + timedelta(days=LOAN_DAYS)).isoformat(),
                new_garment["grade"],
                new_due,
                carried,
                f"exchange for {row['code']}",
                now_iso(),
            ),
        )
        if carried:
            store.execute(
                "INSERT INTO uniform_payments (issue_id, kind, amount_cents,"
                " method, paid_on, created_at)"
                " VALUES (?, 'deposit', ?, 'transfer', ?, ?)",
                (issue_id, carried, on.isoformat(), now_iso()),
            )
        store.audit(
            actor,
            "uniform.exchange",
            "uniform_issue",
            issue_id,
            {
                "code": code,
                "exchanged_from": row["code"],
                "garment": new_garment["code"],
                "person": person["code"],
                "charge_cents": charge,
                "refund_cents": refund,
                "carried_cents": carried,
            },
        )
        view = _issue_view(store, get_issue(store, issue_id), on)
        view["exchanged_from"] = row["code"]
        view["exchange_refund_cents"] = refund
        view["exchange_charge_cents"] = charge
        view["laundry"] = laundry["code"] if laundry else None
        return view


def send_laundry(
    store: Store,
    actor: str | None,
    garment_ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """A shelf garment soiled in store goes for a clean before issue."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        garment = get_garment(store, garment_ref)
        _check_shelf(store, garment)
        laundry = _send_to_laundry(store, garment, None, on)
        store.audit(
            actor,
            "uniform.laundry_send",
            "uniform_laundry",
            int(laundry["id"]),
            {"code": laundry["code"], "garment": garment["code"]},
        )
        return _laundry_view(store, laundry, on)


def collect_laundry(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    """Back from the laundry to the shelf, not before its ready date."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_laundry(store, ref)
        if row["status"] != "in_laundry":
            raise ConflictError(f"{row['code']} is {row['status']}")
        if on < parse_stored_date(row["ready_on"]):
            raise ConflictError(f"{row['code']} is not ready until {row['ready_on']}")
        store.execute(
            "UPDATE uniform_laundry SET status = 'collected',"
            " collected_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "uniform.laundry_collect",
            "uniform_laundry",
            int(row["id"]),
            {"code": row["code"], "garment_id": row["garment_id"]},
        )
        return _laundry_view(store, get_laundry(store, int(row["id"])), on)


def list_garments(
    store: Store,
    *,
    kind: str | None = None,
    status: str | None = None,
    low_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, KINDS, "kind")
    if status is not None:
        require_choice(status, GARMENT_STATUSES, "status")
    sql = "SELECT * FROM uniform_garments WHERE 1 = 1"
    params: list[Any] = []
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY kind, size, id"
    rows = [_garment_view(store, r) for r in store.all(sql, tuple(params))]
    if low_only:
        rows = [r for r in rows if r["low_stock"]]
    return rows


def show_garment(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_garment(store, ref)
    view = _garment_view(store, row)
    view["issue_rows"] = [
        _issue_view(store, r, on)
        for r in store.all(
            "SELECT * FROM uniform_issues WHERE garment_id = ? ORDER BY id",
            (row["id"],),
        )
    ]
    view["laundry_rows"] = [
        _laundry_view(store, r, on)
        for r in store.all(
            "SELECT * FROM uniform_laundry WHERE garment_id = ? ORDER BY id",
            (row["id"],),
        )
    ]
    return view


def list_issues(
    store: Store,
    *,
    person_ref: str | int | None = None,
    garment_ref: str | int | None = None,
    status: str | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, ISSUE_STATUSES, "status")
    sql = "SELECT * FROM uniform_issues WHERE 1 = 1"
    params: list[Any] = []
    if person_ref is not None:
        sql += " AND person_id = ?"
        params.append(get_person(store, person_ref)["id"])
    if garment_ref is not None:
        sql += " AND garment_id = ?"
        params.append(get_garment(store, garment_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY issued_on, id"
    rows = [_issue_view(store, r, on) for r in store.all(sql, tuple(params))]
    if overdue_only:
        rows = [r for r in rows if r["overdue"]]
    return rows


def show_issue(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_issue(store, ref)
    view = _issue_view(store, row, on)
    view["payment_rows"] = [
        {
            "kind": p["kind"],
            "amount_cents": p["amount_cents"],
            "method": p["method"],
            "paid_on": p["paid_on"],
        }
        for p in store.all(
            "SELECT * FROM uniform_payments WHERE issue_id = ? ORDER BY id",
            (row["id"],),
        )
    ]
    return view


def list_laundry(
    store: Store,
    *,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, LAUNDRY_STATUSES, "status")
    sql = "SELECT * FROM uniform_laundry WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY ready_on, id"
    return [_laundry_view(store, r, on) for r in store.all(sql, tuple(params))]


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    issues = list_issues(store, on=on)
    open_issues = [i for i in issues if i["status"] == "issued"]
    left: dict[str, dict[str, Any]] = {}
    for i in open_issues:
        if i["person_status"] == "left":
            entry = left.setdefault(
                str(i["person"]),
                {
                    "person": i["person"],
                    "person_name": i["person_name"],
                    "issues": [],
                    "replacement_cents": 0,
                },
            )
            entry["issues"].append(i["code"])
            entry["replacement_cents"] += int(i["replacement_cost_cents"])
    laundry = list_laundry(store, status="in_laundry", on=on)
    return {
        "on": on.isoformat(),
        "overdue_returns": [
            {
                "code": i["code"],
                "person": i["person"],
                "garment": i["garment"],
                "kind": i["kind"],
                "due_back_on": i["due_back_on"],
                "days_overdue": i["days_overdue"],
            }
            for i in open_issues
            if i["overdue"]
        ],
        "left_holding": sorted(left.values(), key=lambda e: str(e["person"])),
        "deposit_outstanding": [
            {
                "code": i["code"],
                "person": i["person"],
                "amount_cents": i["deposit_outstanding_cents"],
            }
            for i in open_issues
            if int(i["deposit_outstanding_cents"]) > 0
        ],
        "charges_outstanding": [
            {
                "code": i["code"],
                "person": i["person"],
                "amount_cents": i["charge_outstanding_cents"],
            }
            for i in issues
            if int(i["charge_outstanding_cents"]) > 0
        ],
        "laundry_ready": [row["code"] for row in laundry if row["ready"]],
        "laundry_waiting": [
            {
                "code": row["code"],
                "garment": row["garment"],
                "ready_on": row["ready_on"],
            }
            for row in laundry
            if not row["ready"]
        ],
        "low_stock": [
            {
                "code": g["code"],
                "kind": g["kind"],
                "size": g["size"],
                "available": g["available"],
                "reorder_level": g["reorder_level"],
            }
            for g in list_garments(store, status="active", low_only=True, on=on)
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    garments = list_garments(store, on=on)
    by_kind: dict[str, dict[str, int]] = {}
    for g in garments:
        entry = by_kind.setdefault(
            str(g["kind"]),
            {
                "stock": 0,
                "available": 0,
                "issued": 0,
                "in_laundry": 0,
                "written_off": 0,
            },
        )
        entry["stock"] += int(g["stock_qty"])
        entry["available"] += int(g["available"])
        entry["issued"] += int(g["issued"])
        entry["in_laundry"] += int(g["in_laundry"])
        entry["written_off"] += int(g["written_off"])
    issues = list_issues(store, on=on)
    open_issues = [i for i in issues if i["status"] == "issued"]
    by_person: dict[str, dict[str, Any]] = {}
    for i in open_issues:
        entry = by_person.setdefault(
            str(i["person"]),
            {
                "person": i["person"],
                "person_name": i["person_name"],
                "issues": 0,
                "replacement_cents": 0,
                "deposit_paid_cents": 0,
            },
        )
        entry["issues"] += 1
        entry["replacement_cents"] += int(i["replacement_cost_cents"])
        entry["deposit_paid_cents"] += int(i["deposit_paid_cents"])
    laundry_cost = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM uniform_laundry"
    )
    return {
        "on": on.isoformat(),
        "garments": len(garments),
        "by_kind": by_kind,
        "issues": len(issues),
        "open_issues": len(open_issues),
        "deposits_held_cents": sum(int(i["deposit_paid_cents"]) for i in open_issues),
        "deposits_outstanding_cents": sum(
            int(i["deposit_outstanding_cents"]) for i in open_issues
        ),
        "charges_assessed_cents": sum(int(i["charge_cents"]) for i in issues),
        "charges_outstanding_cents": sum(
            int(i["charge_outstanding_cents"]) for i in issues
        ),
        "refunds_cents": sum(int(i["refund_cents"] or 0) for i in issues),
        "laundry_cost_cents": int(laundry_cost["total"]) if laundry_cost else 0,
        "replacement_value_out_cents": sum(
            int(i["replacement_cost_cents"]) for i in open_issues
        ),
        "outstanding_by_person": sorted(
            by_person.values(), key=lambda e: str(e["person"])
        ),
        "due": due_list(store, on=on),
    }
