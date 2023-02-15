"""The museum collection: accessioned artefacts and their loans.

A heritage line is also a museum.  Every artefact is accessioned
once, owned outright or held on loan from its owner, kept on
display, in store, in conservation, or out on loan to another
museum -- and the book must always say which.  Loans out are
agreed for fixed dates with a condition report on dispatch and
another on return; an artefact that comes back worse than it left
goes straight to conservation, and one that does not come back
on time is overdue by derivation, never by someone remembering.

Only owned artefacts may be lent or deaccessioned; a loaned-in
piece belongs to somebody else and goes home, it is never lent
on.  A loan fee, when charged, is invoiced once-only through
billing at dispatch.  Condition checks fall due yearly, sooner
for pieces on open display.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import get_customer, issue_charge_invoice, next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, require_int_range, require_text

KINDS = (
    "locomotive_part",
    "signalling",
    "ticket",
    "document",
    "photograph",
    "uniform",
    "model",
    "other",
)
OWNERSHIPS = ("owned", "loaned_in")
CONDITIONS = ("good", "fair", "poor", "conservation")
CONDITION_RANK = {name: rank for rank, name in enumerate(CONDITIONS)}
STATUSES = (
    "on_display",
    "in_store",
    "on_loan_out",
    "in_conservation",
    "returned_to_owner",
    "deaccessioned",
    "lost",
)
LOAN_STATUSES: dict[str, tuple[str, ...]] = {
    "agreed": ("dispatched", "cancelled"),
    "dispatched": ("returned",),
    "returned": (),
    "cancelled": (),
}
LIVE_LOANS = ("agreed", "dispatched")
# Days between condition checks, by where the piece lives.
CHECK_CYCLE_DAYS = {"on_display": 180, "in_store": 365, "in_conservation": 90}


def get_artefact(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "artefacts", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such artefact: {ref!r}")
    return row


def get_loan(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "artefact_loans", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such artefact loan: {ref!r}")
    return row


def _live_loan(store: Store, artefact_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM artefact_loans WHERE artefact_id = ?"
        " AND status IN ('agreed', 'dispatched') ORDER BY id LIMIT 1",
        (artefact_id,),
    )


def _artefact_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    station = None
    if row["station_id"] is not None:
        station = get_station(store, int(row["station_id"]))["code"]
    loan = _live_loan(store, int(row["id"]))
    last_check = store.one(
        "SELECT MAX(checked_on) AS latest FROM artefact_checks"
        " WHERE artefact_id = ?",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "accession_no": row["accession_no"],
        "name": row["name"],
        "kind": row["kind"],
        "ownership": row["ownership"],
        "owner_name": row["owner_name"] or None,
        "station": station,
        "acquired_on": row["acquired_on"],
        "condition": row["condition"],
        "insured_value_cents": row["insured_value_cents"],
        "insured_value": format_money(int(row["insured_value_cents"])),
        "status": row["status"],
        "live_loan": loan["code"] if loan else None,
        "loan_overdue": bool(
            loan
            and loan["status"] == "dispatched"
            and str(loan["due_back_on"]) < on.isoformat()
        ),
        "last_checked_on": last_check["latest"] if last_check else None,
        "deaccession_reason": row["deaccession_reason"] or None,
    }


def accession(
    store: Store,
    actor: str | None,
    *,
    accession_no: str,
    name: str,
    kind: str,
    acquired_on: date,
    ownership: str = "owned",
    owner_name: str = "",
    station_ref: str | int | None = None,
    condition: str = "good",
    insured_value_cents: int = 0,
    on_display: bool = False,
) -> dict[str, Any]:
    actor = require_actor(actor)
    accession_no = require_text(accession_no, what="accession number", max_len=40)
    name = require_text(name, what="artefact name", max_len=160)
    if kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    if ownership not in OWNERSHIPS:
        raise ValidationError(f"ownership must be one of {', '.join(OWNERSHIPS)}")
    if condition not in CONDITIONS:
        raise ValidationError(f"condition must be one of {', '.join(CONDITIONS)}")
    require_int_range(
        insured_value_cents, what="insured value cents", low=0, high=100_000_000
    )
    if ownership == "loaned_in":
        owner_name = require_text(owner_name, what="owner name", max_len=120)
    elif owner_name.strip():
        raise ValidationError("an owned artefact has no outside owner")
    with store.write():
        clash = store.one(
            "SELECT code FROM artefacts WHERE accession_no = ?", (accession_no,)
        )
        if clash is not None:
            raise ConflictError(
                f"accession number {accession_no!r} is already {clash['code']}"
            )
        station_id = None
        if station_ref is not None:
            station_id = int(get_station(store, station_ref)["id"])
        status = (
            "in_conservation"
            if condition == "conservation"
            else ("on_display" if on_display else "in_store")
        )
        code = next_code(store, "artefacts", "ART")
        artefact_id = store.execute(
            "INSERT INTO artefacts (code, accession_no, name, kind,"
            " ownership, owner_name, station_id, acquired_on, condition,"
            " insured_value_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                accession_no,
                name,
                kind,
                ownership,
                owner_name.strip(),
                station_id,
                acquired_on.isoformat(),
                condition,
                insured_value_cents,
                status,
                now_iso(),
            ),
        )
        store.execute(
            "INSERT INTO artefact_checks (artefact_id, checked_on,"
            " condition, checker, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                artefact_id,
                acquired_on.isoformat(),
                condition,
                actor,
                "accession condition report",
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "artefact.accession",
            "artefact",
            artefact_id,
            {"code": code, "accession_no": accession_no, "kind": kind},
        )
        return _artefact_view(store, get_artefact(store, artefact_id), acquired_on)


def _loan_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    artefact = get_artefact(store, int(row["artefact_id"]))
    overdue = row["status"] == "dispatched" and str(row["due_back_on"]) < on.isoformat()
    return {
        "id": row["id"],
        "code": row["code"],
        "artefact": artefact["code"],
        "artefact_name": artefact["name"],
        "borrower": row["borrower"],
        "purpose": row["purpose"],
        "from_on": row["from_on"],
        "due_back_on": row["due_back_on"],
        "status": row["status"],
        "overdue": overdue,
        "days_overdue": (
            (on - date.fromisoformat(str(row["due_back_on"]))).days if overdue else 0
        ),
        "condition_out": row["condition_out"],
        "condition_in": row["condition_in"],
        "fee_cents": row["fee_cents"],
        "fee": format_money(int(row["fee_cents"])),
        "returned_on": row["returned_on"],
    }


def agree_loan(
    store: Store,
    actor: str | None,
    *,
    artefact_ref: str | int,
    borrower: str,
    purpose: str,
    from_on: date,
    due_back_on: date,
    fee_cents: int = 0,
    customer_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    borrower = require_text(borrower, what="borrower", max_len=160)
    purpose = require_text(purpose, what="loan purpose", max_len=200)
    require_int_range(fee_cents, what="loan fee cents", low=0, high=100_000_000)
    if due_back_on <= from_on:
        raise ValidationError("a loan is due back after it goes out")
    if fee_cents > 0 and customer_ref is None:
        raise ValidationError("a charged loan names the customer to invoice")
    with store.write():
        artefact = get_artefact(store, artefact_ref)
        if artefact["ownership"] != "owned":
            raise ConflictError(
                f"{artefact['code']} is loaned in from {artefact['owner_name']};"
                " it goes home, it is never lent on"
            )
        if artefact["status"] not in ("on_display", "in_store"):
            raise ConflictError(
                f"{artefact['code']} is {artefact['status']}; only a piece on"
                " display or in store can be lent"
            )
        if int(artefact["insured_value_cents"]) <= 0:
            raise ConflictError(
                f"{artefact['code']} has no insured value; value it before it travels"
            )
        clash = store.one(
            "SELECT code FROM artefact_loans WHERE artefact_id = ?"
            " AND status IN ('agreed', 'dispatched')"
            " AND from_on <= ? AND due_back_on >= ?",
            (artefact["id"], due_back_on.isoformat(), from_on.isoformat()),
        )
        if clash is not None:
            raise ConflictError(
                f"{artefact['code']} is already promised on loan {clash['code']}"
                " over those dates"
            )
        customer_id = None
        if customer_ref is not None:
            customer_id = int(get_customer(store, customer_ref)["id"])
        code = next_code(store, "artefact_loans", "ARL")
        loan_id = store.execute(
            "INSERT INTO artefact_loans (code, artefact_id, borrower,"
            " purpose, from_on, due_back_on, status, condition_out,"
            " fee_cents, customer_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'agreed', ?, ?, ?, ?)",
            (
                code,
                artefact["id"],
                borrower,
                purpose,
                from_on.isoformat(),
                due_back_on.isoformat(),
                artefact["condition"],
                fee_cents,
                customer_id,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "artefact.loan_agree",
            "artefact_loan",
            loan_id,
            {"code": code, "artefact": artefact["code"], "borrower": borrower},
        )
        return _loan_view(store, get_loan(store, loan_id), from_on)


def dispatch_loan(
    store: Store, actor: str | None, loan_ref: str | int, *, on: date
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        loan = get_loan(store, loan_ref)
        check_transition("loan", str(loan["status"]), "dispatched", LOAN_STATUSES)
        if on.isoformat() < str(loan["from_on"]):
            raise ConflictError(
                f"loan {loan['code']} is not due out until {loan['from_on']}"
            )
        artefact = get_artefact(store, int(loan["artefact_id"]))
        if artefact["status"] not in ("on_display", "in_store"):
            raise ConflictError(
                f"{artefact['code']} is {artefact['status']}; it cannot travel"
            )
        store.execute(
            "UPDATE artefact_loans SET status = 'dispatched',"
            " condition_out = ? WHERE id = ?",
            (artefact["condition"], loan["id"]),
        )
        store.execute(
            "UPDATE artefacts SET status = 'on_loan_out' WHERE id = ?",
            (artefact["id"],),
        )
        invoice_code = None
        if int(loan["fee_cents"]) > 0:
            invoice = issue_charge_invoice(
                store,
                actor,
                customer_id=int(loan["customer_id"]),
                source_type="artefact_loan",
                source_id=int(loan["id"]),
                description=(
                    f"Loan of {artefact['name']} ({artefact['code']})"
                    f" to {loan['borrower']}"
                ),
                amount_cents=int(loan["fee_cents"]),
                on=on,
                due_on=on + timedelta(days=14),
            )
            invoice_code = invoice["code"]
        store.audit(
            actor,
            "artefact.loan_dispatch",
            "artefact_loan",
            loan["id"],
            {"code": loan["code"], "invoice": invoice_code},
        )
        view = _loan_view(store, get_loan(store, int(loan["id"])), on)
        view["invoice"] = invoice_code
        return view


def return_loan(
    store: Store,
    actor: str | None,
    loan_ref: str | int,
    *,
    on: date,
    condition_in: str,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if condition_in not in CONDITIONS:
        raise ValidationError(f"condition must be one of {', '.join(CONDITIONS)}")
    with store.write():
        loan = get_loan(store, loan_ref)
        check_transition("loan", str(loan["status"]), "returned", LOAN_STATUSES)
        artefact = get_artefact(store, int(loan["artefact_id"]))
        worsened = (
            CONDITION_RANK[condition_in] > CONDITION_RANK[str(loan["condition_out"])]
        )
        store.execute(
            "UPDATE artefact_loans SET status = 'returned', returned_on = ?,"
            " condition_in = ? WHERE id = ?",
            (on.isoformat(), condition_in, loan["id"]),
        )
        new_status = "in_conservation" if worsened else "in_store"
        store.execute(
            "UPDATE artefacts SET status = ?, condition = ? WHERE id = ?",
            (new_status, condition_in, artefact["id"]),
        )
        store.execute(
            "INSERT INTO artefact_checks (artefact_id, checked_on,"
            " condition, checker, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                artefact["id"],
                on.isoformat(),
                condition_in,
                actor,
                f"return condition report, loan {loan['code']}",
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "artefact.loan_return",
            "artefact_loan",
            loan["id"],
            {"code": loan["code"], "condition_in": condition_in, "worsened": worsened},
        )
        view = _loan_view(store, get_loan(store, int(loan["id"])), on)
        view["condition_worsened"] = worsened
        view["artefact_status"] = new_status
        return view


def cancel_loan(
    store: Store, actor: str | None, loan_ref: str | int, *, on: date
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        loan = get_loan(store, loan_ref)
        check_transition("loan", str(loan["status"]), "cancelled", LOAN_STATUSES)
        store.execute(
            "UPDATE artefact_loans SET status = 'cancelled' WHERE id = ?",
            (loan["id"],),
        )
        store.audit(
            actor,
            "artefact.loan_cancel",
            "artefact_loan",
            loan["id"],
            {"code": loan["code"]},
        )
        return _loan_view(store, get_loan(store, int(loan["id"])), on)


def record_check(
    store: Store,
    actor: str | None,
    *,
    artefact_ref: str | int,
    checked_on: date,
    condition: str,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if condition not in CONDITIONS:
        raise ValidationError(f"condition must be one of {', '.join(CONDITIONS)}")
    with store.write():
        artefact = get_artefact(store, artefact_ref)
        if artefact["status"] in ("deaccessioned", "returned_to_owner", "lost"):
            raise ConflictError(
                f"{artefact['code']} is {artefact['status']}; its book is closed"
            )
        if artefact["status"] == "on_loan_out":
            raise ConflictError(
                f"{artefact['code']} is out on loan; check it when it returns"
            )
        store.execute(
            "INSERT INTO artefact_checks (artefact_id, checked_on,"
            " condition, checker, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                artefact["id"],
                checked_on.isoformat(),
                condition,
                actor,
                notes.strip(),
                now_iso(),
            ),
        )
        status = str(artefact["status"])
        if condition == "conservation":
            status = "in_conservation"
        elif status == "in_conservation":
            status = "in_store"
        store.execute(
            "UPDATE artefacts SET condition = ?, status = ? WHERE id = ?",
            (condition, status, artefact["id"]),
        )
        store.audit(
            actor,
            "artefact.check",
            "artefact",
            artefact["id"],
            {"code": artefact["code"], "condition": condition},
        )
        return _artefact_view(
            store, get_artefact(store, int(artefact["id"])), checked_on
        )


def move_artefact(
    store: Store,
    actor: str | None,
    artefact_ref: str | int,
    *,
    to_status: str,
    station_ref: str | int | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Display/store moves, return to owner, deaccession, loss."""
    actor = require_actor(actor)
    allowed = ("on_display", "in_store", "returned_to_owner", "deaccessioned", "lost")
    if to_status not in allowed:
        raise ValidationError(f"move target must be one of {', '.join(allowed)}")
    with store.write():
        artefact = get_artefact(store, artefact_ref)
        if artefact["status"] == "on_loan_out":
            raise ConflictError(
                f"{artefact['code']} is out on loan; it moves when it returns"
            )
        if artefact["status"] in ("deaccessioned", "returned_to_owner", "lost"):
            raise ConflictError(f"{artefact['code']} is {artefact['status']}")
        if to_status == "deaccessioned":
            if artefact["ownership"] != "owned":
                raise ConflictError(
                    f"{artefact['code']} is loaned in; only owned pieces"
                    " are deaccessioned"
                )
            reason = require_text(reason, what="deaccession reason")
        if to_status == "returned_to_owner" and artefact["ownership"] != "loaned_in":
            raise ConflictError(
                f"{artefact['code']} is owned; there is no owner to return it to"
            )
        if to_status == "on_display" and artefact["condition"] == "conservation":
            raise ConflictError(
                f"{artefact['code']} needs conservation before it is displayed"
            )
        station_id = artefact["station_id"]
        if station_ref is not None:
            station_id = int(get_station(store, station_ref)["id"])
        store.execute(
            "UPDATE artefacts SET status = ?, station_id = ?,"
            " deaccession_reason = ? WHERE id = ?",
            (
                to_status,
                station_id,
                reason.strip() if to_status == "deaccessioned" else "",
                artefact["id"],
            ),
        )
        store.audit(
            actor,
            "artefact.move",
            "artefact",
            artefact["id"],
            {"code": artefact["code"], "to": to_status},
        )
        return _artefact_view(store, get_artefact(store, int(artefact["id"])))


def show_artefact(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _artefact_view(store, get_artefact(store, ref), on)


def list_artefacts(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    if kind is not None and kind not in KINDS:
        raise ValidationError(f"kind must be one of {', '.join(KINDS)}")
    rows = store.all("SELECT * FROM artefacts ORDER BY accession_no, id")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    if kind is not None:
        rows = [r for r in rows if r["kind"] == kind]
    return [_artefact_view(store, r, on) for r in rows]


def list_loans(
    store: Store, *, on: date | None = None, overdue_only: bool = False
) -> list[dict[str, Any]]:
    on = on or date.today()
    rows = store.all("SELECT * FROM artefact_loans ORDER BY from_on, id")
    views = [_loan_view(store, r, on) for r in rows]
    if overdue_only:
        views = [v for v in views if v["overdue"]]
    return views


def collection_due(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Overdue loans, condition checks due, unvalued pieces."""
    on = on or date.today()
    checks_due: list[dict[str, Any]] = []
    unvalued: list[dict[str, Any]] = []
    for row in store.all("SELECT * FROM artefacts ORDER BY accession_no, id"):
        if row["status"] in ("deaccessioned", "returned_to_owner", "lost"):
            continue
        view = _artefact_view(store, row, on)
        if int(row["insured_value_cents"]) <= 0:
            unvalued.append(view)
        cycle = CHECK_CYCLE_DAYS.get(str(row["status"]))
        if cycle is None or view["last_checked_on"] is None:
            continue
        due_on = date.fromisoformat(str(view["last_checked_on"])) + timedelta(
            days=cycle
        )
        if due_on <= on:
            view["check_due_on"] = due_on.isoformat()
            checks_due.append(view)
    return {
        "on": on.isoformat(),
        "overdue_loans": list_loans(store, on=on, overdue_only=True),
        "checks_due": checks_due,
        "unvalued": unvalued,
    }


def collection_report(
    store: Store, *, from_date: date, to_date: date
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all("SELECT * FROM artefacts ORDER BY id")
    by_status = {status: 0 for status in STATUSES}
    by_kind: dict[str, int] = {}
    insured_total = 0
    owned_insured = 0
    for row in rows:
        by_status[str(row["status"])] += 1
        by_kind[str(row["kind"])] = by_kind.get(str(row["kind"]), 0) + 1
        if row["status"] not in ("deaccessioned", "returned_to_owner", "lost"):
            insured_total += int(row["insured_value_cents"])
            if row["ownership"] == "owned":
                owned_insured += int(row["insured_value_cents"])
    loans = store.all(
        "SELECT * FROM artefact_loans WHERE from_on BETWEEN ? AND ? ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    fees = sum(
        int(r["fee_cents"]) for r in loans if r["status"] in ("dispatched", "returned")
    )
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "artefacts": len(rows),
        "by_status": [{"status": s, "artefacts": n} for s, n in by_status.items() if n],
        "by_kind": [{"kind": k, "artefacts": n} for k, n in sorted(by_kind.items())],
        "insured_value_cents": insured_total,
        "insured_value": format_money(insured_total),
        "owned_insured_value_cents": owned_insured,
        "loans_agreed": len(loans),
        "loan_fees_cents": fees,
        "loan_fees": format_money(fees),
        "overdue_loans": len(list_loans(store, on=to_date, overdue_only=True)),
    }
