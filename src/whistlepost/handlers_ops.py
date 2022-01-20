"""CLI handlers for database operations: init, audit, digest."""

from __future__ import annotations

import argparse
import json
from typing import Any

from . import __version__
from .store import SCHEMA_VERSION, Store


def _audit_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    sql = "SELECT * FROM audit_log"
    params: tuple[Any, ...] = ()
    if args.entity:
        sql += " WHERE entity = ?"
        params = (args.entity,)
    sql += " ORDER BY id DESC LIMIT ?"
    params = (*params, args.limit)
    entries = []
    for row in store.all(sql, params):
        entries.append(
            {
                "id": row["id"],
                "actor": row["actor"],
                "action": row["action"],
                "entity": row["entity"],
                "entity_id": row["entity_id"],
                "details": json.loads(row["details"]),
                "created_at": row["created_at"],
            }
        )
    entries.reverse()
    return {"audit": entries}


def _digest(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "digest": {
            "version": __version__,
            "schema_version": store.schema_version,
            "counts": store.counts(),
        }
    }


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    audit = subparsers.add_parser("audit", help="audit trail")
    audit_sub = audit.add_subparsers(dest="audit_command", required=True)
    listing = audit_sub.add_parser("list", help="recent audit entries")
    listing.add_argument("--entity")
    listing.add_argument("--limit", type=int, default=50)
    listing.set_defaults(handler=_audit_list)

    digest = subparsers.add_parser("digest", help="database counts and versions")
    digest.set_defaults(handler=_digest)


__all__ = ["SCHEMA_VERSION", "register"]
