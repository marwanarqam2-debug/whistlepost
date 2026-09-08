import json
import os
import sqlite3
import stat
from pathlib import Path

import pytest

from whistlepost import cli
from whistlepost.errors import ValidationError
from whistlepost.schema import MIGRATIONS, SCHEMA_VERSION, TABLES
from whistlepost.store import Store, next_code


def run(db: Path, *args: str) -> int:
    return cli.main(["--db", str(db), *args])


def test_init_and_station_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "station", "list") == 2  # not initialised
    assert run(db, "init") == 0
    assert stat.S_IMODE(os.stat(db).st_mode) == 0o600
    assert (
        run(
            db,
            "--actor",
            "A. Signalman",
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
            "--loop",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "station", "list") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["stations"][0]["code"] == "ALP"
    assert run(db, "line", "summary") == 0
    assert run(db, "digest") == 0
    assert run(db, "audit", "list") == 0
    assert run(db, "audit", "list", "--entity", "station") == 0


def test_cli_exit_codes(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    # missing actor -> 2
    assert run(db, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 2
    assert (
        run(
            db,
            "--actor",
            "A",
            "station",
            "add",
            "ALP",
            "Alport",
            "--milepost-km",
            "0",
        )
        == 0
    )
    # duplicate -> 1 (negative answer)
    assert (
        run(
            db,
            "--actor",
            "A",
            "station",
            "add",
            "ALP",
            "Again",
            "--milepost-km",
            "1",
        )
        == 1
    )
    # unknown station -> 2, also in JSON mode
    capsys.readouterr()
    assert run(db, "--json", "station", "show", "ZZZ") == 2
    err = json.loads(capsys.readouterr().out)
    assert err["error"] == "not_found"


def test_store_migration_from_empty_and_versions(tmp_path: Path):
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        assert store.schema_version == SCHEMA_VERSION
        assert set(store.counts()) == set(TABLES)
    # Reopening keeps data and version.
    with Store(db) as store:
        assert store.schema_version == SCHEMA_VERSION


def test_store_refuses_newer_schema(tmp_path: Path):
    db = tmp_path / "line.db"
    with Store(db, create=True):
        pass
    conn = sqlite3.connect(db)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(ValidationError):
        Store(db)


def test_migrations_are_append_only_sequence():
    versions = [v for v, _ in MIGRATIONS]
    assert versions == list(range(1, SCHEMA_VERSION + 1))


def test_write_rolls_back_on_error(tmp_path: Path):
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        with pytest.raises(RuntimeError):
            with store.write():
                store.execute(
                    "INSERT INTO stations (code, name, milepost_m, platforms,"
                    " created_at) VALUES ('ALP', 'Alport', 0, 1, 'now')"
                )
                raise RuntimeError("boom")
        assert store.counts()["stations"] == 0
        # Nested write joins the outer transaction.
        with store.write():
            with store.write():
                store.audit("A", "test", "station", None, {})
        assert store.counts()["audit_log"] == 1


def test_upgrade_from_every_earlier_version(tmp_path: Path):
    for version, _ in MIGRATIONS:
        db = tmp_path / f"v{version}.db"
        conn = sqlite3.connect(db)
        conn.isolation_level = None
        for target, sql in MIGRATIONS:
            if target <= version:
                conn.executescript(
                    f"BEGIN IMMEDIATE;\n{sql}\n"
                    f"PRAGMA user_version = {target};\nCOMMIT;"
                )
        conn.close()
        with Store(db) as store:
            assert store.schema_version == SCHEMA_VERSION
            assert set(store.counts()) == set(TABLES)


def test_next_code_never_reuses_a_surviving_code(store: Store) -> None:
    assert next_code(store, "customers", "C") == "C0001"
    with store.write():
        for code in ("C0001", "C0002", "C0007", "WALK-IN"):
            store.execute(
                "INSERT INTO customers (code, name, kind, status, created_at)"
                " VALUES (?, ?, 'individual', 'active', '2026-01-01T00:00:00+00:00')",
                (code, code),
            )
    # Highest suffix wins, not the row count: C0008, never a collision.
    assert next_code(store, "customers", "C") == "C0008"
    with store.write():
        store.execute("DELETE FROM customers WHERE code = 'C0001'")
    assert next_code(store, "customers", "C") == "C0008"
    with pytest.raises(ValidationError):
        next_code(store, "customers; DROP TABLE customers", "C")
    with pytest.raises(ValidationError):
        next_code(store, "customers", "c;")


def test_fresh_database_uses_small_pages(tmp_path: Path) -> None:
    # Hundreds of small tables at the 4 KiB default page size made
    # an empty database over 6 MB; fresh databases start at 1 KiB.
    db = tmp_path / "line.db"
    with Store(db, create=True) as store:
        page_size = store.conn.execute("PRAGMA page_size").fetchone()[0]
        assert page_size == 1024
        assert store.schema_version == SCHEMA_VERSION
    assert db.stat().st_size < 3_000_000
    # Reopening keeps the size and the data path working.
    with Store(db) as store:
        assert store.conn.execute("PRAGMA page_size").fetchone()[0] == 1024
        assert set(store.counts()) == set(TABLES)


def test_next_code_ignores_non_numeric_suffixes(store: Store) -> None:
    # A hand-written code sharing the prefix must not move the
    # sequence: only all-digit suffixes count.
    with store.write():
        store.execute(
            "INSERT INTO customers (code, name, kind, status, created_at)"
            " VALUES ('C-OLD', 'Legacy', 'individual', 'active',"
            " '2026-01-01T00:00:00+00:00')"
        )
        store.execute(
            "INSERT INTO customers (code, name, kind, status, created_at)"
            " VALUES ('C0003', 'Third', 'individual', 'active',"
            " '2026-01-01T00:00:00+00:00')"
        )
    assert next_code(store, "customers", "C") == "C0004"
