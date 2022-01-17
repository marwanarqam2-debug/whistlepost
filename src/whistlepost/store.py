"""SQLite persistence: schema, transactions and the audit trail.

One transaction boundary per mutation. ``Store.write`` opens
``BEGIN IMMEDIATE`` so check-then-write rules (timetable conflicts,
certificate checks, invoice balances) re-read inside the lock; nested
calls join the outer transaction. Every mutation writes an audit row
in the same transaction, so a crash can never leave a change without
its attribution.

A Store is safe to share between threads of one process: a re-entrant
lock serialises whole write transactions and individual reads.
Separate processes coordinate through SQLite's own locking.
Database files are created 0600.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import identifiers
from .errors import ValidationError
from .schema import MIGRATIONS, SCHEMA_VERSION, TABLES

__all__ = ["SCHEMA_VERSION", "TABLES", "Store", "lookup_code_or_id", "now_iso"]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def lookup_code_or_id(
    store: Store,
    table: str,
    code_column: str,
    ref: str | int,
    *,
    normalize: Any = None,
) -> dict[str, Any] | None:
    """Code-first lookup shared by coded entities.

    A purely numeric code stays reachable by code; the id is only a
    fallback. ``table``/``code_column`` come from closed literals at
    the call sites and are validated against the identifier allowlist.
    """
    table = identifiers.table(table)
    code_column = identifiers.column(code_column)
    row = None
    if isinstance(ref, str):
        code = normalize(ref) if normalize else ref
        row = store.one(
            f"SELECT * FROM {table} WHERE {code_column} = ?",  # noqa: S608
            (code,),
        )
    if row is None and (isinstance(ref, int) or str(ref).isdigit()):
        row = store.one(
            f"SELECT * FROM {table} WHERE id = ?",  # noqa: S608
            (int(ref),),
        )
    return row


class Store:
    """A Whistlepost database handle."""

    def __init__(self, path: str | Path, *, create: bool = False) -> None:
        self.path = Path(path)
        exists = self.path.exists()
        if not exists and not create:
            raise ValidationError(
                f"database does not exist: {self.path} (run 'whistlepost init')"
            )
        if create:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._depth = 0
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.isolation_level = None  # explicit BEGIN IMMEDIATE below
        try:
            self.conn.execute("PRAGMA foreign_keys = ON")
            self.conn.execute("PRAGMA busy_timeout = 5000")
            self._migrate()
        except BaseException:
            self.conn.close()
            raise
        if self.path.exists():
            os.chmod(self.path, 0o600)

    def _migrate(self) -> None:
        row = self.conn.execute("PRAGMA user_version").fetchone()
        version = int(row[0])
        if version > SCHEMA_VERSION:
            raise ValidationError(
                f"database schema v{version} is newer than this "
                f"Whistlepost (v{SCHEMA_VERSION}); upgrade Whistlepost"
            )
        for target, sql in MIGRATIONS:
            if version < target:
                # executescript implicitly commits any open transaction,
                # so the BEGIN/COMMIT live inside the script itself and
                # the version bump commits atomically with the DDL.
                script = (
                    f"BEGIN IMMEDIATE;\n{sql}\n"
                    f"PRAGMA user_version = {target};\nCOMMIT;"
                )
                try:
                    self.conn.executescript(script)
                except BaseException:
                    if self.conn.in_transaction:
                        self.conn.execute("ROLLBACK")
                    raise
                version = target

    @property
    def schema_version(self) -> int:
        row = self.conn.execute("PRAGMA user_version").fetchone()
        return int(row[0])

    def close(self) -> None:
        with self._lock:
            self.conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    @contextmanager
    def write(self) -> Iterator[None]:
        """Run a mutation inside BEGIN IMMEDIATE; nestable."""
        with self._lock:
            if self._depth:
                self._depth += 1
                try:
                    yield
                finally:
                    self._depth -= 1
                return
            self.conn.execute("BEGIN IMMEDIATE")
            self._depth = 1
            try:
                yield
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")
            finally:
                self._depth = 0

    def one(self, sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
        with self._lock:
            row = self.conn.execute(sql, params).fetchone()
            return dict(row) if row is not None else None

    def all(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> int:
        """Execute a write statement; returns lastrowid."""
        with self._lock:
            cursor = self.conn.execute(sql, params)
            return int(cursor.lastrowid or 0)

    def audit(
        self,
        actor: str,
        action: str,
        entity: str,
        entity_id: int | None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.execute(
            "INSERT INTO audit_log (actor, action, entity, entity_id,"
            " details, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                actor,
                action,
                entity,
                entity_id,
                json.dumps(details or {}, sort_keys=True),
                now_iso(),
            ),
        )

    def counts(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for table in TABLES:
            row = self.one(f"SELECT COUNT(*) AS n FROM {table}")  # noqa: S608
            result[table] = int(row["n"]) if row else 0
        return result
