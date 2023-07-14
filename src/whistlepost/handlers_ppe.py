"""CLI handlers for PPE and uniform issue."""

from __future__ import annotations

import argparse
from typing import Any

from . import ppe
from .handler_helpers import optional_on
from .store import Store
from .values import parse_money_cents


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.add_item(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        category=args.category,
        sizes=args.size,
        unit_cost_cents=parse_money_cents(args.cost),
        service_life_months=args.life_months,
        inspection_months=args.inspection_months,
    )


def _retire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.retire_item(store, args.actor, args.item)


def _receive(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.receive_stock(
        store,
        args.actor,
        args.item,
        size=args.size,
        quantity=args.quantity,
        on=optional_on(args),
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.issue_item(
        store,
        args.actor,
        item_ref=args.item,
        person_ref=args.person,
        size=args.size,
        on=optional_on(args),
    )


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.return_item(
        store,
        args.actor,
        args.issue,
        condition=args.condition,
        on=optional_on(args),
    )


def _replace(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.replace_item(
        store,
        args.actor,
        args.issue,
        reason=args.reason,
        size=args.size,
        on=optional_on(args),
    )


def _lost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.report_lost(
        store,
        args.actor,
        args.issue,
        on=optional_on(args),
        note=args.note or "",
    )


def _inspect(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.inspect_item(
        store,
        args.actor,
        args.issue,
        inspector_ref=args.inspector,
        passed=not args.fail,
        on=optional_on(args),
        note=args.note or "",
    )


def _items(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ppe.list_items(store, category=args.category)
    return {"items": rows, "count": len(rows)}


def _item(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.show_item(store, args.item)


def _issues(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = ppe.list_issues(
        store, person_ref=args.person, status=args.status, on=optional_on(args)
    )
    return {"issues": rows, "count": len(rows)}


def _show_issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.show_issue(store, args.issue, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return ppe.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("ppe", help="PPE and uniform issue")
    sub = cmd.add_subparsers(dest="ppe_command", required=True)

    add = sub.add_parser("add", help="add a catalogue item")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--category", required=True)
    add.add_argument("--size", action="append", required=True)
    add.add_argument("--cost", required=True)
    add.add_argument("--life-months", type=int, required=True)
    add.add_argument("--inspection-months", type=int)
    add.set_defaults(handler=_add)

    retire = sub.add_parser("retire", help="retire a catalogue item")
    retire.add_argument("item")
    retire.set_defaults(handler=_retire)

    receive = sub.add_parser("receive", help="receive stock of a size")
    receive.add_argument("item")
    receive.add_argument("--size", required=True)
    receive.add_argument("--quantity", type=int, required=True)
    receive.add_argument("--on")
    receive.set_defaults(handler=_receive)

    issue = sub.add_parser("issue", help="issue an item to a person")
    issue.add_argument("item")
    issue.add_argument("--person", required=True)
    issue.add_argument("--size", required=True)
    issue.add_argument("--on")
    issue.set_defaults(handler=_issue)

    ret = sub.add_parser("return", help="take an item back")
    ret.add_argument("issue")
    ret.add_argument("--condition", default="good")
    ret.add_argument("--on")
    ret.set_defaults(handler=_return)

    replace = sub.add_parser("replace", help="replace an issued item")
    replace.add_argument("issue")
    replace.add_argument("--reason", required=True)
    replace.add_argument("--size")
    replace.add_argument("--on")
    replace.set_defaults(handler=_replace)

    lost = sub.add_parser("lost", help="report an item lost")
    lost.add_argument("issue")
    lost.add_argument("--on")
    lost.add_argument("--note")
    lost.set_defaults(handler=_lost)

    inspect = sub.add_parser("inspect", help="inspect issued safety kit")
    inspect.add_argument("issue")
    inspect.add_argument("--inspector", required=True)
    inspect.add_argument("--fail", action="store_true")
    inspect.add_argument("--on")
    inspect.add_argument("--note")
    inspect.set_defaults(handler=_inspect)

    items = sub.add_parser("items", help="list catalogue items and stock")
    items.add_argument("--category")
    items.set_defaults(handler=_items)

    item = sub.add_parser("item", help="show one catalogue item")
    item.add_argument("item")
    item.set_defaults(handler=_item)

    issues = sub.add_parser("issues", help="list issues")
    issues.add_argument("--person")
    issues.add_argument("--status")
    issues.add_argument("--on")
    issues.set_defaults(handler=_issues)

    show = sub.add_parser("show-issue", help="show one issue")
    show.add_argument("issue")
    show.add_argument("--on")
    show.set_defaults(handler=_show_issue)

    due = sub.add_parser("due", help="overdue inspections, expiry, low stock")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="stock, issued value and write-offs")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
