"""Observability: are the books actually being kept?

Every mutation already writes an audit row, but nothing reads the
trail back as a whole, so a book nobody has touched since the gala
looks exactly like one kept daily.  This module folds the audit log
into the figures an operator asks about the system itself: which
entity types are active and which have gone stale, who is doing the
writing and how much of it, which days were busiest, which tables
hold rows the audit trail never mentions, and whether the database
underneath is sound.

The audit trail names entities, not tables (``station``, ``person``,
``duty_shift``; a few later books audit under their table name
already, ``apprentices_reviews``).  :func:`entity_table` maps an
entity to its table by exact name, then the regular plurals, then a
short irregular list; ``database`` (export/import/backup) maps to no
table and is reported as unmapped rather than guessed at.  Coverage
is therefore a blind-spot list, not an accusation: child tables
audited through their parent (formation vehicles through the
formation) hold rows with no audit entries of their own and will
appear there.  ``audit_log`` itself is excluded -- it is the trail,
not a book the trail should mention.

``as_of`` is a stated parameter, never ``date.today()`` hidden
inside: audit activity counts entries dated on or before it, so a
past report re-runs to the same numbers.  Row counts, integrity and
coverage rows describe the database as it stands now, and are
labelled as such.  A book is stale when its last activity is more
than ``stale_days`` before ``as_of``.  Everything is derived at read
time in a handful of aggregate queries, however large the trail.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from . import __version__
from .errors import NotFoundError, ValidationError
from .identifiers import table as _table_name
from .schema import SCHEMA_VERSION, TABLES
from .store import Store
from .values import require_int_range, require_text

DEFAULT_STALE_DAYS = 30
DEFAULT_BUSIEST_DAYS = 10

# Audit entities whose table no plural rule reaches.  Everything
# else in the codebase maps by exact name or a regular plural;
# "database" deliberately maps nowhere.
_IRREGULAR_TABLES = {
    "person": "people",
    "notice": "operating_notices",
    "wheelset": "wheelset_units",
}


def entity_table(entity: str) -> str | None:
    """The table an audit entity names, or ``None`` if it names none."""
    if entity in _IRREGULAR_TABLES:
        return _IRREGULAR_TABLES[entity]
    # Suffixing the whole name pluralises its last component, which
    # is where every book name carries its noun.
    candidates = [entity, f"{entity}s", f"{entity}es"]
    if entity.endswith("y"):
        candidates.append(f"{entity[:-1]}ies")
    for candidate in candidates:
        if candidate in TABLES:
            return candidate
    return None


def _check_as_of(as_of: date) -> date:
    if isinstance(as_of, datetime) or not isinstance(as_of, date):
        raise ValidationError(f"as_of must be a date: {as_of!r}")
    return as_of


def _share(entries: int, total: int) -> float | None:
    """Percentage to one decimal, or ``None`` when undefined."""
    if total == 0:
        return None
    return round(100.0 * entries / total, 1)


def _days_since(as_of: date, last_at: str) -> int:
    return (as_of - date.fromisoformat(last_at[:10])).days


def _table_counts(store: Store) -> dict[str, int]:
    """Row counts for every table in one UNION ALL query.

    ``Store.counts`` asks once per table, which is fine for a digest
    but is hundreds of queries here; the names come from ``TABLES``
    and are validated as identifiers before they reach the SQL.
    """
    parts = [
        f"SELECT '{_table_name(name)}' AS name, COUNT(*) AS n"  # noqa: S608
        f" FROM {_table_name(name)}"
        for name in TABLES
    ]
    sql = " UNION ALL ".join(parts)
    return {str(row["name"]): int(row["n"]) for row in store.all(sql)}


def _metrics(store: Store, counts: dict[str, int]) -> dict[str, Any]:
    """Database soundness, mirroring ``portability.health``'s fields."""
    integrity = store.one("PRAGMA integrity_check")
    violations = store.all("PRAGMA foreign_key_check")
    integrity_value = integrity["integrity_check"] if integrity else "unknown"
    return {
        "version": __version__,
        "schema_version": store.schema_version,
        "schema_current": store.schema_version == SCHEMA_VERSION,
        "integrity": integrity_value,
        "integrity_ok": integrity_value == "ok",
        "foreign_key_violations": len(violations),
        "tables": len(TABLES),
        "tables_with_rows": sum(1 for n in counts.values() if n),
        "total_rows": sum(counts.values()),
        "audit_entries_total": counts.get("audit_log", 0),
        "healthy": bool(
            integrity_value == "ok"
            and not violations
            and store.schema_version == SCHEMA_VERSION
        ),
    }


def _coverage(counts: dict[str, int], entities: list[dict[str, Any]]) -> dict[str, Any]:
    """Tables holding rows the audit trail (to ``as_of``) never names."""
    audited = {str(row["table"]) for row in entities if row["table"] is not None}
    uncovered: list[dict[str, Any]] = [
        {"table": name, "rows": counts[name]}
        for name in TABLES
        if name != "audit_log" and counts[name] and name not in audited
    ]
    uncovered.sort(key=lambda row: (-int(row["rows"]), str(row["table"])))
    return {
        "tables_with_rows": sum(
            1 for name in TABLES if name != "audit_log" and counts[name]
        ),
        "tables_with_audit_entries": len(audited),
        "uncovered_tables": uncovered,
        "uncovered_count": len(uncovered),
        "unmapped_entities": sorted(
            str(row["entity"]) for row in entities if row["table"] is None
        ),
        "note": (
            "child tables audited through their parent appear here;"
            " audit_log itself is excluded"
        ),
    }


def observability_report(
    store: Store,
    *,
    as_of: date,
    stale_days: int = DEFAULT_STALE_DAYS,
    busiest_days: int = DEFAULT_BUSIEST_DAYS,
) -> dict[str, Any]:
    """Activity, staleness, coverage and soundness as of a date."""
    as_of = _check_as_of(as_of)
    stale_days = require_int_range(stale_days, what="stale days", low=0, high=3650)
    busiest_days = require_int_range(busiest_days, what="busiest days", low=1, high=100)
    cutoff = as_of.isoformat()

    summary = store.one(
        "SELECT COUNT(*) AS entries,"
        " COUNT(DISTINCT actor) AS actors,"
        " COUNT(DISTINCT entity) AS entity_types,"
        " COUNT(DISTINCT substr(created_at, 1, 10)) AS active_days,"
        " MIN(created_at) AS first_at, MAX(created_at) AS last_at"
        " FROM audit_log WHERE substr(created_at, 1, 10) <= ?",
        (cutoff,),
    )
    summary = summary or {}
    total = int(summary.get("entries") or 0)
    active_days = int(summary.get("active_days") or 0)

    entities = []
    for row in store.all(
        "SELECT entity, COUNT(*) AS entries,"
        " COUNT(DISTINCT actor) AS actors,"
        " COUNT(DISTINCT entity_id) AS records,"
        " COUNT(DISTINCT substr(created_at, 1, 10)) AS active_days,"
        " MIN(created_at) AS first_at, MAX(created_at) AS last_at"
        " FROM audit_log WHERE substr(created_at, 1, 10) <= ?"
        " GROUP BY entity ORDER BY entries DESC, entity",
        (cutoff,),
    ):
        days_since = _days_since(as_of, str(row["last_at"]))
        entities.append(
            {
                "entity": row["entity"],
                "table": entity_table(str(row["entity"])),
                "entries": int(row["entries"]),
                "share_percent": _share(int(row["entries"]), total),
                "distinct_actors": int(row["actors"]),
                "distinct_records": int(row["records"]),
                "active_days": int(row["active_days"]),
                "first_activity_at": row["first_at"],
                "last_activity_at": row["last_at"],
                "days_since_last_activity": days_since,
                "stale": days_since > stale_days,
            }
        )
    stale = sorted(
        (row for row in entities if row["stale"]),
        key=lambda row: (
            -int(row["days_since_last_activity"]),
            str(row["entity"]),
        ),
    )

    actors = [
        {
            "actor": row["actor"],
            "entries": int(row["entries"]),
            "share_percent": _share(int(row["entries"]), total),
            "entity_types_touched": int(row["entity_types"]),
            "active_days": int(row["active_days"]),
            "first_activity_at": row["first_at"],
            "last_activity_at": row["last_at"],
            "days_since_last_activity": _days_since(as_of, str(row["last_at"])),
        }
        for row in store.all(
            "SELECT actor, COUNT(*) AS entries,"
            " COUNT(DISTINCT entity) AS entity_types,"
            " COUNT(DISTINCT substr(created_at, 1, 10)) AS active_days,"
            " MIN(created_at) AS first_at, MAX(created_at) AS last_at"
            " FROM audit_log WHERE substr(created_at, 1, 10) <= ?"
            " GROUP BY actor ORDER BY entries DESC, actor",
            (cutoff,),
        )
    ]

    busiest = [
        {
            "day": row["day"],
            "entries": int(row["entries"]),
            "share_percent": _share(int(row["entries"]), total),
            "distinct_actors": int(row["actors"]),
            "entity_types": int(row["entity_types"]),
        }
        for row in store.all(
            "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS entries,"
            " COUNT(DISTINCT actor) AS actors,"
            " COUNT(DISTINCT entity) AS entity_types"
            " FROM audit_log WHERE substr(created_at, 1, 10) <= ?"
            " GROUP BY day ORDER BY entries DESC, day LIMIT ?",
            (cutoff, busiest_days),
        )
    ]

    counts = _table_counts(store)
    return {
        "as_of": cutoff,
        "stale_days": stale_days,
        "summary": {
            "entries": total,
            "actors": int(summary.get("actors") or 0),
            "entity_types": int(summary.get("entity_types") or 0),
            "active_days": active_days,
            "entries_per_active_day": (
                round(total / active_days, 1) if active_days else None
            ),
            "first_activity_at": summary.get("first_at"),
            "last_activity_at": summary.get("last_at"),
        },
        "entities": entities,
        "actors": actors,
        "busiest_days": busiest,
        "stale_books": stale,
        "stale_count": len(stale),
        "coverage": _coverage(counts, entities),
        "metrics": _metrics(store, counts),
    }


def actor_activity(store: Store, actor: str, *, as_of: date) -> dict[str, Any]:
    """One actor's trail: volume, books touched and actions taken."""
    as_of = _check_as_of(as_of)
    name = require_text(actor, what="actor name", max_len=200)
    cutoff = as_of.isoformat()
    summary = store.one(
        "SELECT COUNT(*) AS entries,"
        " COUNT(DISTINCT entity) AS entity_types,"
        " COUNT(DISTINCT substr(created_at, 1, 10)) AS active_days,"
        " MIN(created_at) AS first_at, MAX(created_at) AS last_at"
        " FROM audit_log WHERE actor = ? AND substr(created_at, 1, 10) <= ?",
        (name, cutoff),
    )
    entries = int(summary["entries"]) if summary else 0
    if not entries:
        raise NotFoundError(
            f"no audit entries for actor {name!r} on or before {cutoff}"
        )
    total_row = store.one(
        "SELECT COUNT(*) AS n FROM audit_log WHERE substr(created_at, 1, 10) <= ?",
        (cutoff,),
    )
    total = int(total_row["n"]) if total_row else 0
    entities = [
        {
            "entity": row["entity"],
            "table": entity_table(str(row["entity"])),
            "entries": int(row["entries"]),
            "last_activity_at": row["last_at"],
        }
        for row in store.all(
            "SELECT entity, COUNT(*) AS entries,"
            " MAX(created_at) AS last_at FROM audit_log"
            " WHERE actor = ? AND substr(created_at, 1, 10) <= ?"
            " GROUP BY entity ORDER BY entries DESC, entity",
            (name, cutoff),
        )
    ]
    actions = [
        {"action": row["action"], "entries": int(row["entries"])}
        for row in store.all(
            "SELECT action, COUNT(*) AS entries FROM audit_log"
            " WHERE actor = ? AND substr(created_at, 1, 10) <= ?"
            " GROUP BY action ORDER BY entries DESC, action",
            (name, cutoff),
        )
    ]
    busiest = store.one(
        "SELECT substr(created_at, 1, 10) AS day, COUNT(*) AS entries FROM audit_log"
        " WHERE actor = ? AND substr(created_at, 1, 10) <= ?"
        " GROUP BY day ORDER BY entries DESC, day LIMIT 1",
        (name, cutoff),
    )
    last_at = str(summary["last_at"]) if summary else ""
    return {
        "actor": name,
        "as_of": cutoff,
        "entries": entries,
        "share_percent": _share(entries, total),
        "entity_types_touched": int(summary["entity_types"]) if summary else 0,
        "active_days": int(summary["active_days"]) if summary else 0,
        "first_activity_at": summary["first_at"] if summary else None,
        "last_activity_at": summary["last_at"] if summary else None,
        "days_since_last_activity": _days_since(as_of, last_at),
        "busiest_day": (
            {"day": busiest["day"], "entries": int(busiest["entries"])}
            if busiest
            else None
        ),
        "entities": entities,
        "actions": actions,
    }
