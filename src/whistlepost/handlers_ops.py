"""CLI handlers for database operations: audit, digest, portability."""

from __future__ import annotations

import argparse
import json
from typing import Any

from . import __version__, portability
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


def _export(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return portability.export_to(store, args.actor, args.path)


def _import(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return portability.import_from(store, args.actor, args.path)


def _backup(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return portability.backup_to(store, args.actor, args.path)


def _restore(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return portability.restore_from(store, args.actor, args.path)


def _health(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"health": portability.health(store)}


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    audit = subparsers.add_parser("audit", help="audit trail")
    audit_sub = audit.add_subparsers(dest="audit_command", required=True)
    listing = audit_sub.add_parser("list", help="recent audit entries")
    listing.add_argument("--entity")
    listing.add_argument("--limit", type=int, default=50)
    listing.set_defaults(handler=_audit_list)

    digest = subparsers.add_parser("digest", help="database counts and versions")
    digest.set_defaults(handler=_digest)

    export = subparsers.add_parser(
        "export", help="export every table to a checksummed JSON file"
    )
    export.add_argument("path")
    export.set_defaults(handler=_export)

    import_cmd = subparsers.add_parser(
        "import", help="import an export into a fresh, empty database"
    )
    import_cmd.add_argument("path")
    import_cmd.set_defaults(handler=_import)

    backup = subparsers.add_parser(
        "backup", help="consistent SQLite backup of the live database"
    )
    backup.add_argument("path")
    backup.set_defaults(handler=_backup)

    restore = subparsers.add_parser(
        "restore", help="replace the database with a verified backup"
    )
    restore.add_argument("path")
    restore.set_defaults(handler=_restore)

    health = subparsers.add_parser("health", help="integrity, counts and audit span")
    health.set_defaults(handler=_health)


__all__ = ["SCHEMA_VERSION", "register"]
