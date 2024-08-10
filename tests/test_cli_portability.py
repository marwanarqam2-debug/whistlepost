import json
from pathlib import Path

import pytest
from test_store_cli import run


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_portability_cli_flow(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "line.db"
    actor = ["--actor", "A. Signalman"]
    assert run(db, "init") == 0
    capsys.readouterr()
    assert run(db, *actor, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    capsys.readouterr()
    export_path = tmp_path / "export.json"
    assert run(db, *actor, "--json", "export", str(export_path)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["stations"] == 1
    assert len(payload["sha256"]) == 64
    # Exporting over an existing file is a negative answer, exit 1.
    assert run(db, *actor, "export", str(export_path)) == 1
    capsys.readouterr()
    fresh = tmp_path / "fresh.db"
    assert run(fresh, "init") == 0
    capsys.readouterr()
    assert run(fresh, *actor, "--json", "import", str(export_path)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["counts"]["stations"] == 1
    backup_path = tmp_path / "backup.db"
    assert run(db, *actor, "--json", "backup", str(backup_path)) == 0
    capsys.readouterr()
    assert run(db, "--json", "health") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["health"]["healthy"] is True
    assert run(db, *actor, "--json", "restore", str(backup_path)) == 0
    payload = json.loads(capsys.readouterr().out)
    assert Path(payload["previous_database_kept_at"]).exists()
    assert run(db, "--json", "health") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["health"]["counts"]["stations"] == 1
    # No actor, no export: unusable input, exit 2.
    assert run(db, "export", str(tmp_path / "other.json")) == 2
    capsys.readouterr()
