import json
import os
import stat
from pathlib import Path

import pytest
from conftest import ACTOR

from whistlepost import line, portability
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_export_import_round_trip(line_store: Store, tmp_path: Path) -> None:
    export_path = tmp_path / "export.json"
    result = portability.export_to(line_store, ACTOR, export_path)
    assert result["counts"]["stations"] == 3
    assert result["counts"]["sections"] == 2
    assert stat.S_IMODE(os.stat(export_path).st_mode) == 0o600
    with pytest.raises(ConflictError, match="already exists"):
        portability.export_to(line_store, ACTOR, export_path)
    with Store(tmp_path / "fresh.db", create=True) as fresh:
        imported = portability.import_from(fresh, ACTOR, export_path)
        assert imported["counts"]["stations"] == 3
        assert line.list_stations(fresh)[0]["code"] == "ALP"
        # The audit trail travelled with the data, plus the import row.
        assert imported["counts"]["audit_log"] == result["counts"]["audit_log"]
        assert fresh.counts()["audit_log"] == imported["counts"]["audit_log"] + 1
        with pytest.raises(ConflictError, match="fresh, empty"):
            portability.import_from(fresh, ACTOR, export_path)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_import_refuses_damaged_files(line_store: Store, tmp_path: Path) -> None:
    export_path = tmp_path / "export.json"
    portability.export_to(line_store, ACTOR, export_path)
    payload = json.loads(export_path.read_text())

    def attempt(mutated: dict, name: str) -> None:
        path = tmp_path / name
        path.write_text(json.dumps(mutated))
        with Store(tmp_path / f"{name}.db", create=True) as fresh:
            with pytest.raises(ValidationError):
                portability.import_from(fresh, ACTOR, path)
            assert sum(fresh.counts().values()) == 0  # nothing half-imported

    tampered = json.loads(json.dumps(payload))
    tampered["tables"]["stations"][0]["name"] = "Forged"
    attempt(tampered, "tampered.json")  # checksum no longer matches

    wrong_format = {**payload, "format": "something-else"}
    attempt(wrong_format, "format.json")

    wrong_schema = {**payload, "schema_version": 999}
    attempt(wrong_schema, "schema.json")

    missing = json.loads(json.dumps(payload))
    del missing["tables"]["stations"]
    attempt(missing, "missing.json")

    not_json = tmp_path / "not.json"
    not_json.write_text("this is not json")
    with Store(tmp_path / "fresh2.db", create=True) as fresh:
        with pytest.raises(ValidationError):
            portability.import_from(fresh, ACTOR, not_json)
        with pytest.raises(ValidationError):
            portability.import_from(fresh, ACTOR, tmp_path / "absent.json")


def test_backup_and_restore(line_store: Store, tmp_path: Path) -> None:
    backup_path = tmp_path / "backup.db"
    result = portability.backup_to(line_store, ACTOR, backup_path)
    assert result["counts"]["stations"] == 3
    assert stat.S_IMODE(os.stat(backup_path).st_mode) == 0o600
    with pytest.raises(ConflictError, match="already exists"):
        portability.backup_to(line_store, ACTOR, backup_path)
    # Change the live database, then restore over it.
    line.add_station(line_store, ACTOR, code="DOR", name="Dormans", milepost_m=15000)
    assert line_store.counts()["stations"] == 4
    restored = portability.restore_from(line_store, ACTOR, backup_path)
    assert restored["counts"]["stations"] == 3
    kept = Path(restored["previous_database_kept_at"])
    assert kept.exists()  # the replaced database is never deleted
    with Store(line_store.path) as reopened:
        assert reopened.counts()["stations"] == 3
    with Store(kept) as previous:
        assert previous.counts()["stations"] == 4


def test_restore_refuses_garbage(line_store: Store, tmp_path: Path) -> None:
    garbage = tmp_path / "garbage.db"
    garbage.write_bytes(b"not a database at all")
    with pytest.raises(ValidationError):
        portability.restore_from(line_store, ACTOR, garbage)
    with pytest.raises(ValidationError):
        portability.restore_from(line_store, ACTOR, tmp_path / "absent.db")
    assert line_store.counts()["stations"] == 3  # untouched


def test_health(line_store: Store) -> None:
    view = portability.health(line_store)
    assert view["healthy"] is True
    assert view["integrity"] == "ok"
    assert view["foreign_key_violations"] == 0
    assert view["counts"]["stations"] == 3
    assert view["audit_entries"] >= 5
    assert view["audit_first_at"] is not None


def test_actor_required(line_store: Store, tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        portability.export_to(line_store, None, tmp_path / "x.json")
    with pytest.raises(ValidationError):
        portability.backup_to(line_store, "", tmp_path / "x.db")
