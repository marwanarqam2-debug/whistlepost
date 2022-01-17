"""Append-only schema migrations.

Each migration is ``(version, sql)`` and is applied once, in order, to
any database older than that version. Never edit a shipped migration:
add a new one. ``SCHEMA_VERSION`` is the newest version and
``TABLES`` lists every application table (used by export/backup and by
the migration tests that upgrade from every earlier version).
"""

from __future__ import annotations

# Invoice charge sources, widened append-only as billing features land.
# The CHECK on invoice_lines is rebuilt by the store when this grows.
INVOICE_SOURCE_TYPES: tuple[str, ...] = ()

_MIGRATION_1 = """
CREATE TABLE stations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    milepost_m INTEGER NOT NULL CHECK (milepost_m >= 0),
    platforms INTEGER NOT NULL CHECK (platforms >= 1),
    has_loop INTEGER NOT NULL DEFAULT 0 CHECK (has_loop IN (0, 1)),
    has_water INTEGER NOT NULL DEFAULT 0 CHECK (has_water IN (0, 1)),
    has_coal INTEGER NOT NULL DEFAULT 0 CHECK (has_coal IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'seasonal', 'closed')),
    opened_year INTEGER CHECK (opened_year BETWEEN 1800 AND 2100),
    created_at TEXT NOT NULL
);
CREATE TABLE sections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    from_station_id INTEGER NOT NULL REFERENCES stations(id),
    to_station_id INTEGER NOT NULL REFERENCES stations(id),
    length_m INTEGER NOT NULL CHECK (length_m > 0),
    track TEXT NOT NULL DEFAULT 'single' CHECK (track IN ('single', 'double')),
    gradient_denominator INTEGER NOT NULL DEFAULT 0
        CHECK (gradient_denominator = 0 OR gradient_denominator >= 20),
    speed_limit_kmh INTEGER NOT NULL CHECK (speed_limit_kmh BETWEEN 5 AND 160),
    token_block INTEGER NOT NULL DEFAULT 1 CHECK (token_block IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'restricted', 'closed')),
    created_at TEXT NOT NULL,
    CHECK (from_station_id <> to_station_id)
);
CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    details TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_sections_from ON sections(from_station_id);
CREATE INDEX idx_sections_to ON sections(to_station_id);
CREATE INDEX idx_audit_entity ON audit_log(entity, entity_id);
"""

MIGRATIONS: tuple[tuple[int, str], ...] = ((1, _MIGRATION_1),)

SCHEMA_VERSION = MIGRATIONS[-1][0]

TABLES: tuple[str, ...] = ("stations", "sections", "audit_log")
