"""CLI handlers for the actor registry."""

from __future__ import annotations

import argparse
from typing import Any

from . import actors
from .handler_helpers import optional_on
from .store import Store


def _add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actors.register_actor(
        store,
        args.actor,
        name=args.name,
        role=args.role,
        person_ref=args.person,
        on=optional_on(args),
    )


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actors.show_actor(store, args.actor_ref)


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = actors.list_actors(store, role=args.role, status=args.status)
    return {"actors": rows, "count": len(rows)}


def _role(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actors.set_role(
        store,
        args.actor,
        args.actor_ref,
        args.role,
        reason=args.reason or "",
        on=optional_on(args),
    )


def _status(status: str) -> Any:
    def handler(store: Store, args: argparse.Namespace) -> dict[str, Any]:
        return actors.set_status(
            store,
            args.actor,
            args.actor_ref,
            status,
            reason=args.reason or "",
            on=optional_on(args),
        )

    return handler


def _policy_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actors.actor_policy(store)


def _policy_set(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actors.set_actor_policy(
        store,
        args.actor,
        require_registry=args.require_registry,
        on=optional_on(args),
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return actors.actor_report(
        store, on=optional_on(args), dormant_days=args.dormant_days
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "actor", help="who may write: the actor registry and its roles"
    )
    sub = cmd.add_subparsers(dest="actor_command", required=True)

    add = sub.add_parser("add", help="register an actor (first must be admin)")
    add.add_argument("name")
    add.add_argument("--role", choices=actors.ROLES, required=True)
    add.add_argument("--person", help="crew-book person this actor is")
    add.add_argument("--on")
    add.set_defaults(handler=_add)

    show = sub.add_parser("show", help="one actor with events and activity")
    show.add_argument("actor_ref")
    show.set_defaults(handler=_show)

    listing = sub.add_parser("list", help="actors on the registry")
    listing.add_argument("--role", choices=actors.ROLES)
    listing.add_argument("--status", choices=actors.STATUSES)
    listing.set_defaults(handler=_list)

    role = sub.add_parser("role", help="change an actor's role (admins only)")
    role.add_argument("actor_ref")
    role.add_argument("role", choices=actors.ROLES)
    role.add_argument("--reason")
    role.add_argument("--on")
    role.set_defaults(handler=_role)

    for name, help_text, status in (
        ("suspend", "suspend an actor, with a reason", "suspended"),
        ("reinstate", "reinstate a suspended actor", "active"),
    ):
        action = sub.add_parser(name, help=help_text)
        action.add_argument("actor_ref")
        action.add_argument("--reason")
        action.add_argument("--on")
        action.set_defaults(handler=_status(status))

    policy = sub.add_parser("policy", help="whether an empty registry refuses writes")
    policy_sub = policy.add_subparsers(dest="policy_command", required=True)
    policy_show = policy_sub.add_parser("show", help="current actor policy")
    policy_show.set_defaults(handler=_policy_show)
    policy_set = policy_sub.add_parser("set", help="change the actor policy")
    policy_group = policy_set.add_mutually_exclusive_group(required=True)
    policy_group.add_argument(
        "--require-registry", dest="require_registry", action="store_true"
    )
    policy_group.add_argument(
        "--no-require-registry", dest="require_registry", action="store_false"
    )
    policy_set.add_argument("--on")
    policy_set.set_defaults(handler=_policy_set)

    report = sub.add_parser(
        "report", help="registry coverage, dormancy, unregistered history"
    )
    report.add_argument("--on")
    report.add_argument("--dormant-days", type=int, default=actors.DEFAULT_DORMANT_DAYS)
    report.set_defaults(handler=_report)
