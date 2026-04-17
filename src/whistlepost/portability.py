"""Export, backup, restore and health: the data outlives the tool.

A heritage railway's records -- bookings, medicals, accounts -- are
worth more than any one program, so Whistlepost can hand them over
whole.  ``export`` writes every table to one JSON document with a
manifest (format, schema version, row counts and a SHA-256 over the
canonical table payload).  ``import`` refuses anything that is not
exactly that shape: wrong format, a schema version this build does
not know, a checksum that does not match, unknown or missing
tables, or rows whose columns do not match the live schema.  It
only ever writes into a fresh, empty database, inside one
transaction with foreign keys checked at the end, so a bad file
leaves nothing half-imported.

``backup`` uses SQLite's own backup API for a consistent copy of
the live database (safe while the railway is running), and
``restore`` verifies a backup -- integrity check, schema version,
table inventory -- before it is allowed to replace anything; the
replaced database is kept beside the new one rather than deleted.
Export and backup files carry personal data, so they are created
``0600`` and never overwrite an existing file silently.

``health`` is the operator's one-command answer: schema version,
integrity, foreign-key violations, per-table counts and the audit
trail's span.  It reports; it never repairs.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from .errors import ConflictError, ValidationError
from .identifiers import column, table
from .mutations import require_actor
from .schema import SCHEMA_VERSION, TABLES
from .store import Store

EXPORT_FORMAT = "whistlepost-export"
EXPORT_FORMAT_VERSION = 1


def _canonical(tables: dict[str, Any]) -> bytes:
    return json.dumps(
        tables, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _checksum(tables: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical(tables)).hexdigest()


def _write_private(path: Path, data: bytes) -> None:
    if path.exists():
        raise ConflictError(f"{path} already exists; refusing to overwrite it silently")
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    os.chmod(path, 0o600)


def export_data(store: Store) -> dict[str, Any]:
    """The whole database as one checksummed, self-describing dict."""
    tables: dict[str, Any] = {}
    for name in TABLES:
        tables[name] = store.all(
            f"SELECT * FROM {table(name)} ORDER BY rowid"  # noqa: S608
        )
    return {
        "format": EXPORT_FORMAT,
        "format_version": EXPORT_FORMAT_VERSION,
        "whistlepost_version": __version__,
        "schema_version": store.schema_version,
        "exported_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "counts": {name: len(rows) for name, rows in tables.items()},
        "sha256": _checksum(tables),
        "tables": tables,
    }


def export_to(store: Store, actor: str | None, path: str | Path) -> dict[str, Any]:
    actor = require_actor(actor)
    payload = export_data(store)
    target = Path(path)
    _write_private(
        target,
        (json.dumps(payload, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    )
    with store.write():
        store.audit(
            actor,
            "portability.export",
            "database",
            None,
            {"path": str(target), "sha256": payload["sha256"]},
        )
    return {
        "exported_to": str(target),
        "schema_version": payload["schema_version"],
        "sha256": payload["sha256"],
        "counts": payload["counts"],
        "total_rows": sum(payload["counts"].values()),
    }


def _load_export(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ValidationError(f"cannot read export file {path}: {exc}") from exc
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ValidationError(f"{path} is not a JSON export: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValidationError(f"{path} is not a Whistlepost export document")
    if payload.get("format") != EXPORT_FORMAT:
        raise ValidationError(
            f"{path} has format {payload.get('format')!r}," f" not {EXPORT_FORMAT!r}"
        )
    if payload.get("format_version") != EXPORT_FORMAT_VERSION:
        raise ValidationError(
            f"export format version {payload.get('format_version')!r}"
            f" is not supported (want {EXPORT_FORMAT_VERSION})"
        )
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValidationError(
            f"export is schema v{payload.get('schema_version')}; this"
            f" Whistlepost imports schema v{SCHEMA_VERSION} only --"
            " export again from a matching version"
        )
    tables = payload.get("tables")
    if not isinstance(tables, dict):
        raise ValidationError("export carries no tables object")
    unknown = sorted(set(tables) - set(TABLES))
    missing = sorted(set(TABLES) - set(tables))
    if unknown or missing:
        raise ValidationError(
            f"export tables do not match this schema:"
            f" unknown {unknown or 'none'}, missing {missing or 'none'}"
        )
    if payload.get("sha256") != _checksum(tables):
        raise ValidationError(
            "export checksum does not match its tables; the file is"
            " damaged or was edited -- refusing to import it"
        )
    counts = payload.get("counts")
    if isinstance(counts, dict):
        for name in TABLES:
            rows = tables[name]
            if not isinstance(rows, list) or counts.get(name) != len(rows):
                raise ValidationError(
                    f"export count for {name} does not match its rows"
                )
    return payload


def _live_columns(store: Store, name: str) -> list[str]:
    rows = store.all(f"PRAGMA table_info({table(name)})")  # noqa: S608
    return [str(r["name"]) for r in rows]


def import_from(store: Store, actor: str | None, path: str | Path) -> dict[str, Any]:
    """Load an export into a fresh, empty database, all or nothing."""
    actor = require_actor(actor)
    payload = _load_export(Path(path))
    tables: dict[str, Any] = payload["tables"]
    existing = {name: n for name, n in store.counts().items() if n}
    if existing:
        raise ConflictError(
            "import only writes into a fresh, empty database; this one"
            f" already holds rows in {', '.join(sorted(existing))}"
        )
    columns = {name: _live_columns(store, name) for name in TABLES}
    for name in TABLES:
        for row in tables[name]:
            if not isinstance(row, dict) or sorted(row) != sorted(columns[name]):
                raise ValidationError(
                    f"a {name} row's columns do not match the live schema"
                )
    with store.write():
        # Rows arrive in TABLES order, which is parent-first, but a
        # self-referencing table may still need its own rows in id
        # order (export guarantees that).  Foreign keys are checked
        # explicitly before commit either way.
        for name in TABLES:
            cols = columns[name]
            placeholders = ", ".join("?" for _ in cols)
            sql = (
                f"INSERT INTO {table(name)}"  # noqa: S608
                f" ({', '.join(column(c) for c in cols)})"
                f" VALUES ({placeholders})"
            )
            for row in tables[name]:
                store.execute(sql, tuple(row[c] for c in cols))
        violations = store.all("PRAGMA foreign_key_check")
        if violations:
            raise ValidationError(
                f"import would break {len(violations)} foreign key(s);"
                " nothing was imported"
            )
        store.audit(
            actor,
            "portability.import",
            "database",
            None,
            {"path": str(path), "sha256": payload["sha256"]},
        )
    return {
        "imported_from": str(path),
        "schema_version": payload["schema_version"],
        "sha256": payload["sha256"],
        "counts": {name: len(tables[name]) for name in TABLES},
        "total_rows": sum(len(tables[name]) for name in TABLES),
    }


def backup_to(store: Store, actor: str | None, path: str | Path) -> dict[str, Any]:
    actor = require_actor(actor)
    # Refuse before any file exists, not at the audit write after.
    store.authorize(actor, "portability.backup")
    target = Path(path)
    if target.exists():
        raise ConflictError(
            f"{target} already exists; refusing to overwrite it silently"
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(descriptor)
    try:
        destination = sqlite3.connect(target)
        try:
            store.conn.backup(destination)
        finally:
            destination.close()
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    os.chmod(target, 0o600)
    with store.write():
        store.audit(
            actor, "portability.backup", "database", None, {"path": str(target)}
        )
    return {
        "backed_up_to": str(target),
        "schema_version": store.schema_version,
        "counts": store.counts(),
        "total_rows": sum(store.counts().values()),
    }


def _verify_backup(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise ValidationError(f"backup file does not exist: {path}")
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    except sqlite3.Error as exc:
        raise ValidationError(f"cannot open backup {path}: {exc}") from exc
    try:
        conn.row_factory = sqlite3.Row
        integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise ValidationError(
                f"backup {path} fails its integrity check: {integrity}"
            )
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise ValidationError(
                f"backup is schema v{version}, newer than this"
                f" Whistlepost (v{SCHEMA_VERSION})"
            )
        present = {
            str(r[0])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        missing = [name for name in TABLES if name not in present]
        if version == SCHEMA_VERSION and missing:
            raise ValidationError(f"backup is missing table(s): {', '.join(missing)}")
        counts = {}
        for name in TABLES:
            if name in present:
                counts[name] = int(
                    conn.execute(
                        f"SELECT COUNT(*) FROM {table(name)}"  # noqa: S608
                    ).fetchone()[0]
                )
        return {"schema_version": version, "counts": counts}
    except sqlite3.Error as exc:
        raise ValidationError(f"backup {path} is not a SQLite database: {exc}") from exc
    finally:
        conn.close()


def restore_from(store: Store, actor: str | None, path: str | Path) -> dict[str, Any]:
    """Replace the live database with a verified backup.

    The current database file is kept beside the restored one with a
    timestamped suffix; restore never deletes the only copy of
    anything.  The caller must reopen the store afterwards.
    """
    actor = require_actor(actor)
    source = Path(path)
    verified = _verify_backup(source)
    live = store.path
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    kept = live.with_name(f"{live.name}.pre-restore-{stamp}")
    if kept.exists():
        raise ConflictError(f"{kept} already exists; restore again in a second")
    store.conn.commit()
    source_conn = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        # Copy into a scratch file first: the live database is only
        # touched once the restored copy is complete on disk.
        scratch = live.with_name(f"{live.name}.restore-scratch")
        if scratch.exists():
            raise ConflictError(f"{scratch} already exists; remove it first")
        descriptor = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(descriptor)
        try:
            destination = sqlite3.connect(scratch)
            try:
                source_conn.backup(destination)
            finally:
                destination.close()
        except BaseException:
            scratch.unlink(missing_ok=True)
            raise
    finally:
        source_conn.close()
    os.replace(live, kept)
    try:
        os.replace(scratch, live)
    except BaseException:
        os.replace(kept, live)
        raise
    os.chmod(live, 0o600)
    os.chmod(kept, 0o600)
    return {
        "restored_from": str(source),
        "database": str(live),
        "previous_database_kept_at": str(kept),
        "schema_version": verified["schema_version"],
        "counts": verified["counts"],
        "total_rows": sum(verified["counts"].values()),
        "actor": actor,
        "note": "reopen the database; the restored copy is live",
    }


def health(store: Store) -> dict[str, Any]:
    integrity = store.one("PRAGMA integrity_check")
    violations = store.all("PRAGMA foreign_key_check")
    counts = store.counts()
    audit = store.one(
        "SELECT COUNT(*) AS n, MIN(created_at) AS first_at,"
        " MAX(created_at) AS last_at FROM audit_log"
    )
    return {
        "version": __version__,
        "schema_version": store.schema_version,
        "database": str(store.path),
        "integrity": integrity["integrity_check"] if integrity else "unknown",
        "foreign_key_violations": len(violations),
        "tables": len(TABLES),
        "total_rows": sum(counts.values()),
        "counts": counts,
        "audit_entries": int(audit["n"]) if audit else 0,
        "audit_first_at": audit["first_at"] if audit else None,
        "audit_last_at": audit["last_at"] if audit else None,
        "healthy": bool(
            integrity
            and integrity["integrity_check"] == "ok"
            and not violations
            and store.schema_version == SCHEMA_VERSION
        ),
    }
