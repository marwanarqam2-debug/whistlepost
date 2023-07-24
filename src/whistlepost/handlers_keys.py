"""CLI handlers for the key and padlock register."""

from __future__ import annotations

import argparse
from typing import Any

from . import keys
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _add_lock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.add_lock(
        store,
        args.actor,
        code=args.code,
        name=args.name,
        kind=args.kind,
        station_ref=args.station,
        max_copies=args.max_copies,
        rekey_cost_cents=(parse_money_cents(args.rekey_cost) if args.rekey_cost else 0),
    )


def _cut(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.cut_key(
        store,
        args.actor,
        args.lock,
        serial=args.serial,
        authoriser_ref=args.authoriser,
        on=optional_on(args),
    )


def _issue(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.issue_key(
        store,
        args.actor,
        args.key,
        person_ref=args.person,
        due_on=parse_date(args.due),
        on=optional_on(args),
        purpose=args.purpose or "",
    )


def _return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.return_key(
        store,
        args.actor,
        args.key,
        damaged=args.damaged,
        on=optional_on(args),
    )


def _lost(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.report_lost(
        store,
        args.actor,
        args.key,
        on=optional_on(args),
        note=args.note or "",
    )


def _verify(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.verify_key(store, args.actor, args.key, on=optional_on(args))


def _destroy(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.destroy_key(
        store,
        args.actor,
        args.key,
        witness_ref=args.witness,
        on=optional_on(args),
    )


def _rekey(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.rekey_lock(
        store,
        args.actor,
        args.lock,
        reason=args.reason,
        cost_cents=parse_money_cents(args.cost) if args.cost else None,
        on=optional_on(args),
    )


def _retire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.retire_lock(store, args.actor, args.lock)


def _locks(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = keys.list_locks(store, kind=args.kind)
    return {"locks": rows, "count": len(rows)}


def _lock(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.show_lock(store, args.lock)


def _list_keys(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = keys.list_keys(
        store,
        lock_ref=args.lock,
        person_ref=args.person,
        status=args.status,
        on=optional_on(args),
    )
    return {"keys": rows, "count": len(rows)}


def _show_key(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.show_key(store, args.key, on=optional_on(args))


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.due_list(store, on=optional_on(args))


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return keys.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("key", help="key and padlock register")
    sub = cmd.add_subparsers(dest="key_command", required=True)

    add = sub.add_parser("add-lock", help="register a lock")
    add.add_argument("code")
    add.add_argument("name")
    add.add_argument("--kind", required=True)
    add.add_argument("--station")
    add.add_argument("--max-copies", type=int, default=6)
    add.add_argument("--rekey-cost")
    add.set_defaults(handler=_add_lock)

    cut = sub.add_parser("cut", help="cut a copy, under authorisation")
    cut.add_argument("lock")
    cut.add_argument("--serial", required=True)
    cut.add_argument("--authoriser", required=True)
    cut.add_argument("--on")
    cut.set_defaults(handler=_cut)

    issue = sub.add_parser("issue", help="issue a key to a person")
    issue.add_argument("key")
    issue.add_argument("--person", required=True)
    issue.add_argument("--due", required=True)
    issue.add_argument("--on")
    issue.add_argument("--purpose")
    issue.set_defaults(handler=_issue)

    ret = sub.add_parser("return", help="take a key back")
    ret.add_argument("key")
    ret.add_argument("--damaged", action="store_true")
    ret.add_argument("--on")
    ret.set_defaults(handler=_return)

    lost = sub.add_parser("lost", help="report a key lost")
    lost.add_argument("key")
    lost.add_argument("--on")
    lost.add_argument("--note")
    lost.set_defaults(handler=_lost)

    verify = sub.add_parser("verify", help="record a holder presenting a key")
    verify.add_argument("key")
    verify.add_argument("--on")
    verify.set_defaults(handler=_verify)

    destroy = sub.add_parser("destroy", help="destroy a key under witness")
    destroy.add_argument("key")
    destroy.add_argument("--witness", required=True)
    destroy.add_argument("--on")
    destroy.set_defaults(handler=_destroy)

    rekey = sub.add_parser("rekey", help="rekey a lock, superseding old keys")
    rekey.add_argument("lock")
    rekey.add_argument("--reason", required=True)
    rekey.add_argument("--cost")
    rekey.add_argument("--on")
    rekey.set_defaults(handler=_rekey)

    retire = sub.add_parser("retire-lock", help="retire a lock")
    retire.add_argument("lock")
    retire.set_defaults(handler=_retire)

    locks = sub.add_parser("locks", help="list locks and their holders")
    locks.add_argument("--kind")
    locks.set_defaults(handler=_locks)

    lock = sub.add_parser("lock", help="show one lock")
    lock.add_argument("lock")
    lock.set_defaults(handler=_lock)

    listing = sub.add_parser("list", help="list keys")
    listing.add_argument("--lock")
    listing.add_argument("--person")
    listing.add_argument("--status")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list_keys)

    show = sub.add_parser("show", help="show one key")
    show.add_argument("key")
    show.add_argument("--on")
    show.set_defaults(handler=_show_key)

    due = sub.add_parser("due", help="overdue, unverified, rekey-needed")
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="register totals and rekey bill")
    report.add_argument("--on")
    report.set_defaults(handler=_report)
