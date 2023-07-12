"""PPE and uniform issue: kit people are trusted with, tracked.

A heritage railway issues hi-vis, boots, gloves, lamps, overalls
and station uniform, and the safety items are not optional extras:
a guard without a current hi-vis vest or a shunter in worn-out
boots is an incident waiting for a date.  The catalogue names each
item kind with its sizes, unit cost, service life in months and,
for safety items, how often it must be inspected.  Stock is held
per size; issuing takes from stock, returning puts serviceable kit
back, and writing off does not.

An issue belongs to a person who must be active.  Safety items
carry a next-inspection date derived from the catalogue interval;
inspecting records pass or fail, a fail condemns the item on the
spot (it leaves the person's hands and never returns to stock),
and an overdue inspection is derived, never stored.  Replacement
is one act: the old issue closes with its reason -- worn, damaged,
lost, outgrown, expired -- and a fresh issue of the same item
opens, so a person never silently holds two of the same thing.
Expiry is derived from issue date plus service life; expired kit
still in someone's hands is named in the due list alongside
overdue inspections, people who have left still holding kit, and
sizes running low.  The report prices what is out, what was
written off and what replacement will cost this year.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .membership import add_months
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import (
    format_money,
    normalize_code,
    require_int_range,
    require_text,
)

CATEGORIES = ("safety", "uniform", "tools")
ISSUE_STATUSES: dict[str, tuple[str, ...]] = {
    "issued": ("returned", "replaced", "condemned", "lost"),
    "returned": (),
    "replaced": (),
    "condemned": (),
    "lost": (),
}
REPLACE_REASONS = ("worn", "damaged", "outgrown", "expired", "upgraded")
CONDITIONS = ("good", "worn", "damaged")
LOW_STOCK = 2


def get_item(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "ppe_items", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such PPE item: {ref!r}")
    return row


def get_issue(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(store, "ppe_issues", "code", ref, normalize=normalize_code)
    if row is None:
        raise NotFoundError(f"no such PPE issue: {ref!r}")
    return row


def _sizes(row: dict[str, Any]) -> list[str]:
    return [s for s in str(row["sizes"]).split(",") if s]


def _stock(store: Store, item_id: int) -> dict[str, int]:
    rows = store.all(
        "SELECT size, quantity FROM ppe_stock WHERE item_id = ?", (item_id,)
    )
    return {str(r["size"]): int(r["quantity"]) for r in rows}


def _item_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    stock = _stock(store, int(row["id"]))
    out = store.one(
        "SELECT COUNT(*) AS n FROM ppe_issues"
        " WHERE item_id = ? AND status = 'issued'",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "category": row["category"],
        "sizes": _sizes(row),
        "unit_cost_cents": row["unit_cost_cents"],
        "unit_cost": format_money(int(row["unit_cost_cents"])),
        "service_life_months": row["service_life_months"],
        "inspection_months": row["inspection_months"],
        "status": row["status"],
        "stock": stock,
        "stock_total": sum(stock.values()),
        "issued_out": int(out["n"]) if out else 0,
        "low_sizes": [size for size, qty in sorted(stock.items()) if qty <= LOW_STOCK],
    }


def add_item(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    category: str,
    sizes: list[str],
    unit_cost_cents: int,
    service_life_months: int,
    inspection_months: int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="PPE item code")
    name = require_text(name, what="item name", max_len=120)
    if category not in CATEGORIES:
        raise ValidationError(f"category must be one of {', '.join(CATEGORIES)}")
    clean_sizes = [s.strip().upper() for s in sizes if s.strip()]
    if not clean_sizes or len(set(clean_sizes)) != len(clean_sizes):
        raise ValidationError("sizes must be a non-empty list without repeats")
    if any(len(s) > 12 for s in clean_sizes):
        raise ValidationError("a size is at most 12 characters")
    require_int_range(unit_cost_cents, what="unit cost", low=0, high=10**9)
    require_int_range(service_life_months, what="service life", low=1, high=240)
    if category == "safety" and inspection_months is None:
        raise ValidationError("a safety item needs an inspection interval")
    if inspection_months is not None:
        require_int_range(inspection_months, what="inspection interval", low=1, high=60)
        if inspection_months > service_life_months:
            raise ValidationError(
                "the inspection interval cannot pass the service life"
            )
    with store.write():
        if store.one("SELECT id FROM ppe_items WHERE code = ?", (code,)):
            raise ConflictError(f"PPE item {code} already exists")
        item_id = store.execute(
            "INSERT INTO ppe_items (code, name, category, sizes,"
            " unit_cost_cents, service_life_months, inspection_months,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                code,
                name,
                category,
                ",".join(clean_sizes),
                unit_cost_cents,
                service_life_months,
                inspection_months,
                now_iso(),
            ),
        )
        for size in clean_sizes:
            store.execute(
                "INSERT INTO ppe_stock (item_id, size, quantity)" " VALUES (?, ?, 0)",
                (item_id, size),
            )
        store.audit(
            actor, "ppe.item_add", "ppe_item", item_id, {"code": code, "name": name}
        )
        return _item_view(store, get_item(store, item_id))


def retire_item(store: Store, actor: str | None, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        item = get_item(store, ref)
        if item["status"] == "retired":
            raise ConflictError(f"PPE item {item['code']} is already retired")
        out = store.one(
            "SELECT COUNT(*) AS n FROM ppe_issues"
            " WHERE item_id = ? AND status = 'issued'",
            (item["id"],),
        )
        if out is not None and int(out["n"]):
            raise ConflictError(
                f"{out['n']} of {item['code']} are still issued;"
                " take them back before retiring it"
            )
        store.execute(
            "UPDATE ppe_items SET status = 'retired' WHERE id = ?", (item["id"],)
        )
        store.audit(
            actor,
            "ppe.item_retire",
            "ppe_item",
            int(item["id"]),
            {"code": item["code"]},
        )
        return _item_view(store, get_item(store, int(item["id"])))


def receive_stock(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    size: str,
    quantity: int,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(quantity, what="quantity", low=1, high=100_000)
    on = on or date.today()
    with store.write():
        item = get_item(store, ref)
        if item["status"] != "active":
            raise ConflictError(f"PPE item {item['code']} is retired")
        size = _checked_size(item, size)
        store.execute(
            "UPDATE ppe_stock SET quantity = quantity + ?"
            " WHERE item_id = ? AND size = ?",
            (quantity, item["id"], size),
        )
        store.execute(
            "INSERT INTO ppe_movements (item_id, size, kind, quantity,"
            " on_date, created_at) VALUES (?, ?, 'received', ?, ?, ?)",
            (item["id"], size, quantity, on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "ppe.receive",
            "ppe_item",
            int(item["id"]),
            {"code": item["code"], "size": size, "quantity": quantity},
        )
        return _item_view(store, get_item(store, int(item["id"])))


def _checked_size(item: dict[str, Any], size: str) -> str:
    size = size.strip().upper()
    if size not in _sizes(item):
        raise ValidationError(
            f"{item['code']} comes in {', '.join(_sizes(item))}, not {size!r}"
        )
    return size


def _expires_on(item: dict[str, Any], issued_on: date) -> date:
    return add_months(issued_on, int(item["service_life_months"]))


def _next_inspection(
    store: Store, item: dict[str, Any], issue: dict[str, Any]
) -> date | None:
    if item["inspection_months"] is None:
        return None
    last = store.one(
        "SELECT MAX(on_date) AS on_date FROM ppe_inspections WHERE issue_id = ?",
        (issue["id"],),
    )
    base = (
        date.fromisoformat(str(last["on_date"]))
        if last is not None and last["on_date"]
        else date.fromisoformat(str(issue["issued_on"]))
    )
    return add_months(base, int(item["inspection_months"]))


def _issue_view(
    store: Store, row: dict[str, Any], on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    item = get_item(store, int(row["item_id"]))
    person = store.one(
        "SELECT code, status FROM people WHERE id = ?", (row["person_id"],)
    )
    issued_on = date.fromisoformat(str(row["issued_on"]))
    expires = _expires_on(item, issued_on)
    next_inspection = (
        _next_inspection(store, item, row) if row["status"] == "issued" else None
    )
    inspections = store.one(
        "SELECT COUNT(*) AS n FROM ppe_inspections WHERE issue_id = ?", (row["id"],)
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "item": item["code"],
        "item_name": item["name"],
        "category": item["category"],
        "size": row["size"],
        "person": str(person["code"]) if person else None,
        "person_status": str(person["status"]) if person else None,
        "issued_on": row["issued_on"],
        "expires_on": expires.isoformat(),
        "expired": row["status"] == "issued" and expires < on,
        "next_inspection_on": (
            next_inspection.isoformat() if next_inspection else None
        ),
        "inspection_overdue": bool(
            next_inspection is not None and next_inspection < on
        ),
        "inspections": int(inspections["n"]) if inspections else 0,
        "status": row["status"],
        "closed_on": row["closed_on"],
        "close_reason": row["close_reason"],
        "replaces": row["replaces_issue_id"],
        "unit_cost_cents": item["unit_cost_cents"],
    }


def _open_issue(
    store: Store,
    actor: str,
    item: dict[str, Any],
    person: dict[str, Any],
    size: str,
    on: date,
    replaces_issue_id: int | None,
) -> int:
    stock = _stock(store, int(item["id"])).get(size, 0)
    if stock < 1:
        raise ConflictError(f"no {item['code']} in size {size} in stock")
    store.execute(
        "UPDATE ppe_stock SET quantity = quantity - 1"
        " WHERE item_id = ? AND size = ?",
        (item["id"], size),
    )
    code = next_code(store, "ppe_issues", "PPE")
    issue_id = store.execute(
        "INSERT INTO ppe_issues (code, item_id, person_id, size,"
        " issued_on, status, replaces_issue_id, created_at)"
        " VALUES (?, ?, ?, ?, ?, 'issued', ?, ?)",
        (
            code,
            item["id"],
            person["id"],
            size,
            on.isoformat(),
            replaces_issue_id,
            now_iso(),
        ),
    )
    store.execute(
        "INSERT INTO ppe_movements (item_id, size, kind, quantity,"
        " on_date, created_at) VALUES (?, ?, 'issued', -1, ?, ?)",
        (item["id"], size, on.isoformat(), now_iso()),
    )
    store.audit(
        actor,
        "ppe.issue",
        "ppe_issue",
        issue_id,
        {"code": code, "item": item["code"], "person": person["code"]},
    )
    return issue_id


def issue_item(
    store: Store,
    actor: str | None,
    *,
    item_ref: str | int,
    person_ref: str | int,
    size: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        item = get_item(store, item_ref)
        if item["status"] != "active":
            raise ConflictError(f"PPE item {item['code']} is retired")
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " kit is issued to active people only"
            )
        size = _checked_size(item, size)
        held = store.one(
            "SELECT code FROM ppe_issues WHERE item_id = ?"
            " AND person_id = ? AND status = 'issued'",
            (item["id"], person["id"]),
        )
        if held is not None:
            raise ConflictError(
                f"{person['code']} already holds {item['code']}"
                f" ({held['code']}); replace it instead"
            )
        issue_id = _open_issue(store, actor, item, person, size, on, None)
        return _issue_view(store, get_issue(store, issue_id), on)


def _close_issue(
    store: Store,
    actor: str,
    issue: dict[str, Any],
    status: str,
    on: date,
    reason: str,
    *,
    restock: bool,
) -> None:
    check_transition("issue", str(issue["status"]), status, ISSUE_STATUSES)
    if on < date.fromisoformat(str(issue["issued_on"])):
        raise ValidationError("an issue cannot close before it was issued")
    store.execute(
        "UPDATE ppe_issues SET status = ?, closed_on = ?,"
        " close_reason = ? WHERE id = ?",
        (status, on.isoformat(), reason, issue["id"]),
    )
    if restock:
        store.execute(
            "UPDATE ppe_stock SET quantity = quantity + 1"
            " WHERE item_id = ? AND size = ?",
            (issue["item_id"], issue["size"]),
        )
        store.execute(
            "INSERT INTO ppe_movements (item_id, size, kind, quantity,"
            " on_date, created_at) VALUES (?, ?, 'returned', 1, ?, ?)",
            (issue["item_id"], issue["size"], on.isoformat(), now_iso()),
        )
    store.audit(
        actor,
        f"ppe.{status}",
        "ppe_issue",
        int(issue["id"]),
        {"code": issue["code"], "reason": reason},
    )


def return_item(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    condition: str = "good",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if condition not in CONDITIONS:
        raise ValidationError(f"condition must be one of {', '.join(CONDITIONS)}")
    on = on or date.today()
    with store.write():
        issue = get_issue(store, ref)
        # Worn or damaged kit is written off, not put back on the shelf.
        status = "returned" if condition == "good" else "condemned"
        _close_issue(
            store,
            actor,
            issue,
            status,
            on,
            f"returned {condition}",
            restock=condition == "good",
        )
        return _issue_view(store, get_issue(store, int(issue["id"])), on)


def replace_item(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    size: str | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if reason not in REPLACE_REASONS:
        raise ValidationError(f"reason must be one of {', '.join(REPLACE_REASONS)}")
    on = on or date.today()
    with store.write():
        issue = get_issue(store, ref)
        item = get_item(store, int(issue["item_id"]))
        person = get_person(store, int(issue["person_id"]))
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']};"
                " take the kit back instead of replacing it"
            )
        new_size = _checked_size(item, size) if size else str(issue["size"])
        # Check stock before closing the old issue so a failed
        # replacement leaves the person still holding their kit.
        if _stock(store, int(item["id"])).get(new_size, 0) < 1:
            raise ConflictError(
                f"no {item['code']} in size {new_size} in stock to replace with"
            )
        _close_issue(store, actor, issue, "replaced", on, reason, restock=False)
        issue_id = _open_issue(
            store, actor, item, person, new_size, on, int(issue["id"])
        )
        return _issue_view(store, get_issue(store, issue_id), on)


def report_lost(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        issue = get_issue(store, ref)
        _close_issue(
            store,
            actor,
            issue,
            "lost",
            on,
            note.strip()[:300] or "reported lost",
            restock=False,
        )
        return _issue_view(store, get_issue(store, int(issue["id"])), on)


def inspect_item(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    inspector_ref: str | int,
    passed: bool,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        issue = get_issue(store, ref)
        if issue["status"] != "issued":
            raise ConflictError(
                f"issue {issue['code']} is {issue['status']};"
                " only kit in someone's hands is inspected"
            )
        item = get_item(store, int(issue["item_id"]))
        if item["inspection_months"] is None:
            raise ValidationError(f"{item['code']} has no inspection regime")
        inspector = get_person(store, inspector_ref)
        if inspector["status"] != "active":
            raise ConflictError(f"inspector {inspector['code']} is not active")
        if int(inspector["id"]) == int(issue["person_id"]):
            raise ConflictError("nobody inspects their own safety kit")
        if on < date.fromisoformat(str(issue["issued_on"])):
            raise ValidationError("an inspection cannot predate the issue")
        store.execute(
            "INSERT INTO ppe_inspections (issue_id, inspector_id,"
            " on_date, passed, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                issue["id"],
                inspector["id"],
                on.isoformat(),
                int(passed),
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ppe.inspect",
            "ppe_issue",
            int(issue["id"]),
            {"code": issue["code"], "passed": passed},
        )
        if not passed:
            # A failed safety item is condemned on the spot.
            _close_issue(
                store,
                actor,
                issue,
                "condemned",
                on,
                note.strip()[:300] or "failed inspection",
                restock=False,
            )
        return _issue_view(store, get_issue(store, int(issue["id"])), on)


def list_items(store: Store, *, category: str | None = None) -> list[dict[str, Any]]:
    if category is not None and category not in CATEGORIES:
        raise ValidationError(f"category must be one of {', '.join(CATEGORIES)}")
    sql = "SELECT * FROM ppe_items WHERE 1 = 1"
    params: list[Any] = []
    if category is not None:
        sql += " AND category = ?"
        params.append(category)
    sql += " ORDER BY category, code"
    return [_item_view(store, r) for r in store.all(sql, tuple(params))]


def show_item(store: Store, ref: str | int) -> dict[str, Any]:
    return _item_view(store, get_item(store, ref))


def list_issues(
    store: Store,
    *,
    person_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in ISSUE_STATUSES:
        raise ValidationError(
            f"status must be one of {', '.join(sorted(ISSUE_STATUSES))}"
        )
    sql = "SELECT * FROM ppe_issues WHERE 1 = 1"
    params: list[Any] = []
    if person_ref is not None:
        sql += " AND person_id = ?"
        params.append(get_person(store, person_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY issued_on, code"
    return [_issue_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_issue(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _issue_view(store, get_issue(store, ref), on)


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    open_issues = [
        _issue_view(store, r, on)
        for r in store.all(
            "SELECT * FROM ppe_issues WHERE status = 'issued' ORDER BY code"
        )
    ]
    return {
        "on": on.isoformat(),
        "inspection_overdue": [i for i in open_issues if i["inspection_overdue"]],
        "expired": [i for i in open_issues if i["expired"]],
        "held_by_inactive": [i for i in open_issues if i["person_status"] != "active"],
        "expiring_90d": [
            i
            for i in open_issues
            if not i["expired"]
            and date.fromisoformat(str(i["expires_on"])) <= on + timedelta(days=90)
        ],
        "low_stock": [
            {"item": v["code"], "size": size, "quantity": v["stock"][size]}
            for v in list_items(store)
            if v["status"] == "active"
            for size in v["low_sizes"]
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    items = list_items(store)
    open_issues = list_issues(store, status="issued", on=on)
    closed = store.all(
        "SELECT i.status AS status, COUNT(*) AS n,"
        " COALESCE(SUM(t.unit_cost_cents), 0) AS cents"
        " FROM ppe_issues i JOIN ppe_items t ON t.id = i.item_id"
        " WHERE i.status IN ('condemned', 'lost', 'replaced')"
        " GROUP BY i.status"
    )
    write_offs = {
        str(r["status"]): {"count": int(r["n"]), "cents": int(r["cents"])}
        for r in closed
    }
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "items": len(items),
        "stock_units": sum(int(v["stock_total"]) for v in items),
        "stock_value_cents": sum(
            int(v["stock_total"]) * int(v["unit_cost_cents"]) for v in items
        ),
        "issued_out": len(open_issues),
        "issued_value_cents": sum(int(i["unit_cost_cents"]) for i in open_issues),
        "inspection_overdue": len(due["inspection_overdue"]),
        "expired_out": len(due["expired"]),
        "held_by_inactive": len(due["held_by_inactive"]),
        "replacement_due_90d_cents": sum(
            int(i["unit_cost_cents"]) for i in due["expiring_90d"]
        ),
        "write_offs": write_offs,
        "write_off_cents": sum(v["cents"] for v in write_offs.values()),
    }
