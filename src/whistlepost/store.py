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
import re
import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

from . import identifiers
from .errors import AuthorizationError, NotFoundError, ValidationError
from .schema import MIGRATIONS, SCHEMA_VERSION, TABLES
from .structured_logging import audit_logger

__all__ = [
    "SCHEMA_VERSION",
    "TABLES",
    "Store",
    "get_record",
    "lookup_code_or_id",
    "parse_stored_date",
    "next_code",
    "now_iso",
]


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


def get_record(store: Store, table: str, ref: str | int, what: str) -> dict[str, Any]:
    """Fetch one coded row or raise ``NotFoundError`` naming ``what``.

    The single home for the lookup every domain module needs: codes
    match case-insensitively (surrounding space ignored) and a numeric
    reference falls back to the row id, exactly as
    :func:`lookup_code_or_id` defines.
    """
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def parse_stored_date(text: Any) -> date:
    """Parse an ISO date read back from the database."""
    return date.fromisoformat(str(text))


_PREFIX_RE = re.compile(r"^[A-Z][A-Z0-9-]{0,9}$")


def next_code(store: Store, table: str, prefix: str) -> str:
    """Next sequential code for ``table``: ``prefix`` + zero-padded number.

    Derived from the highest numeric suffix already present, not from
    a row count, so deleting a row can never make the generator hand
    out a code that a surviving row still carries.  ``table`` is
    validated against the identifier allowlist and ``prefix`` against
    a closed pattern; callers pass literals for both.  Run it inside
    ``Store.write`` (every mutation does) so two writers cannot race
    for the same number.
    """
    table = identifiers.table(table)
    if not _PREFIX_RE.match(prefix):
        raise ValidationError(f"invalid code prefix: {prefix!r}")
    # One aggregate over the code index instead of fetching every
    # code with the prefix: only all-digit suffixes count, exactly
    # as a Python-side scan would judge them.
    row = store.one(
        f"SELECT MAX(CAST(substr(code, ?) AS INTEGER)) AS highest"  # noqa: S608
        f" FROM {table} WHERE code LIKE ?"
        " AND length(substr(code, ?)) > 0"
        " AND substr(code, ?) NOT GLOB '*[^0-9]*'",
        (len(prefix) + 1, f"{prefix}%", len(prefix) + 1, len(prefix) + 1),
    )
    highest = int(row["highest"]) if row and row["highest"] is not None else 0
    return f"{prefix}{highest + 1:04d}"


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
        self._actor_count: tuple[int, int, bool] | None = None
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.isolation_level = None  # explicit BEGIN IMMEDIATE below
        try:
            self.conn.execute("PRAGMA foreign_keys = ON")
            self.conn.execute("PRAGMA busy_timeout = 5000")
            if not exists or self.path.stat().st_size == 0:
                # A fresh database starts life at 1 KiB pages: the
                # schema carries hundreds of small tables and
                # indexes, and at the 4 KiB default each one costs
                # a full page whether it holds a row or not, which
                # tripled the empty file.  Existing databases keep
                # the page size they were created with.
                self.conn.execute("PRAGMA page_size = 1024")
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
        if version == 0:
            # A brand-new database has nothing to preserve between
            # migrations, so the whole schema lands in one
            # transaction: one fsync instead of one per migration,
            # and a failed creation leaves an empty file rather
            # than a half-built schema.  Upgrades of a database
            # that already holds data keep the per-migration
            # transactions below, so each version bump still
            # commits atomically with its DDL.
            body = "\n".join(sql for _target, sql in MIGRATIONS)
            script = (
                f"BEGIN IMMEDIATE;\n{body}\n"
                f"PRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;"
            )
            try:
                self.conn.executescript(script)
            except BaseException:
                if self.conn.in_transaction:
                    self.conn.execute("ROLLBACK")
                raise
            return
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

    def authorize(self, actor: str, action: str) -> None:
        """Refuse a write by an actor the registry does not allow.

        Enforcement lives here, at the audit write every mutation
        already makes inside its transaction, so no domain module
        can forget it and a refused change rolls back whole.  An
        empty registry enforces nothing (the original free-text
        attribution) unless the actor policy requires a registry,
        in which case an empty registry refuses every write but
        the bootstrap registration; the bootstrap registration
        that creates the
        first admin is allowed, and importing into a fresh empty
        database is allowed because the registry arrives with the
        data being imported.
        """
        # The registry size is cached on the handle: authorize runs
        # on every audit write, and recounting the actors table
        # each time made every mutation pay for a scan.  The cache
        # is dropped whenever an actor-registry audit row lands
        # (see audit) or data is imported, the only ways the
        # registry can change under this handle.
        # Keyed by PRAGMA data_version, which SQLite bumps when
        # another connection commits, so a registry created by a
        # second process is never masked by this handle's cache.
        if action.startswith("actor."):
            # Registry-changing writes re-read the registry: the
            # bootstrap registration must see the row it just
            # inserted, not the empty registry cached before it.
            self._actor_count = None
        version_row = self.one("PRAGMA data_version")
        data_version = int(version_row["data_version"]) if version_row else 0
        if self._actor_count is None or self._actor_count[0] != data_version:
            rows = self.all("SELECT 1 AS one FROM actors LIMIT 2")
            policy = self.one("SELECT require_registry FROM actor_policy WHERE id = 1")
            self._actor_count = (
                data_version,
                len(rows),
                bool(policy and policy["require_registry"]),
            )
        registered = self._actor_count[1]
        require_registry = self._actor_count[2]
        if action == "portability.import":
            return
        if registered == 0:
            # Enabling the policy on an empty registry is the one
            # write that must succeed there; relaxing it again
            # waits for the bootstrap admin.
            if require_registry and action != "actor.policy_require":
                raise AuthorizationError(
                    "this database requires a registered actor for"
                    " every write (actor policy), and the registry"
                    " is empty; register the first admin to proceed"
                )
            return
        if action == "actor.registered" and registered == 1:
            return
        found = self.one("SELECT role, status FROM actors WHERE name = ?", (actor,))
        if found is None:
            raise AuthorizationError(
                f"{actor} is not a registered actor; an admin must"
                " register them before they can write"
            )
        if found["status"] != "active":
            raise AuthorizationError(
                f"{actor} is suspended and cannot write;"
                " an admin must reinstate them first"
            )
        if found["role"] not in ("admin", "operator"):
            raise AuthorizationError(
                f"{actor} is registered as a viewer; viewers cannot write"
            )

    def audit(
        self,
        actor: str,
        action: str,
        entity: str,
        entity_id: int | None,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.authorize(actor, action)
        if action.startswith("actor.") or action == "portability.import":
            self._actor_count = None
        audit_logger().info(
            "mutation",
            extra={
                "actor": actor,
                "action": action,
                "entity": entity,
                "entity_id": entity_id,
            },
        )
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
