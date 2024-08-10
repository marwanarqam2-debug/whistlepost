import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_uniform_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    actor = ["--actor", "A. Signalman"]
    setup = (
        ("person", "add", "GD01", "Gwen Guard"),
        (
            "person",
            "competency",
            "GD01",
            "guard",
            "--assessed",
            "2024-01-01",
            "--expires",
            "2025-01-01",
        ),
        ("person", "add", "DR01", "Dan Driver"),
        (
            "person",
            "competency",
            "DR01",
            "driver",
            "--assessed",
            "2024-01-01",
            "--expires",
            "2025-01-01",
        ),
    )
    for args in setup:
        assert run(db, *actor, *args) == 0, args
    capsys.readouterr()

    assert (
        run(
            db,
            "--json",
            *actor,
            "uniform",
            "add",
            "--kind",
            "jacket",
            "--size",
            "42R",
            "--replacement",
            "120",
            "--cleaning",
            "8",
            "--stock",
            "2",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "UNIF0001"
    assert payload["deposit_cents"] == 6000
    assert payload["available"] == 2
    assert (
        run(
            db,
            *actor,
            "uniform",
            "add",
            "--kind",
            "jacket",
            "--size",
            "44R",
            "--replacement",
            "120",
            "--deposit",
            "50",
            "--stock",
            "1",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()

    # Mutations need an actor; station dress does not go to a driver.
    assert run(db, "uniform", "issue", "UNIF0001", "GD01") == 2
    capsys.readouterr()
    assert (
        run(db, *actor, "uniform", "issue", "UNIF0001", "DR01", "--on", "2024-06-01")
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "uniform",
            "issue",
            "UNIF0001",
            "GD01",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "UNIS0001"
    assert payload["deposit_due_cents"] == 6000
    assert payload["status"] == "issued"

    assert (
        run(
            db,
            "--json",
            *actor,
            "uniform",
            "pay",
            "UNIS0001",
            "--amount",
            "60",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["deposit_paid_cents"] == 6000
    assert payload["deposit_outstanding_cents"] == 0

    # Swap 42R for 44R: 5000 of deposit carries, 1000 is refunded.
    assert (
        run(
            db,
            "--json",
            *actor,
            "uniform",
            "exchange",
            "UNIS0001",
            "UNIF0002",
            "--on",
            "2024-06-02",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["code"] == "UNIS0002"
    assert payload["deposit_paid_cents"] == 5000
    assert payload["exchange_refund_cents"] == 1000
    assert payload["laundry"] == "LAUN0001"

    # Back damaged with a named charge: refund is deposit less charge,
    # and the jacket goes to the laundry, not the shelf.
    assert (
        run(
            db,
            "--json",
            *actor,
            "uniform",
            "return",
            "UNIS0002",
            "--condition",
            "damaged",
            "--charge",
            "20",
            "--on",
            "2024-06-03",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "returned"
    assert payload["charge_cents"] == 2000
    assert payload["refund_cents"] == 3000
    assert payload["laundry"] == "LAUN0002"
    assert payload["laundry_ready_on"] == "2024-06-06"

    # The laundry keeps it until its ready date.
    assert run(db, *actor, "uniform", "collect", "LAUN0002", "--on", "2024-06-05") == 1
    capsys.readouterr()
    assert (
        run(
            db,
            "--json",
            *actor,
            "uniform",
            "collect",
            "LAUN0002",
            "--on",
            "2024-06-06",
        )
        == 0
    )
    assert json.loads(capsys.readouterr().out)["status"] == "collected"

    assert run(db, "--json", "uniform", "list", "--kind", "jacket") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert run(db, "--json", "uniform", "show", "UNIF0001", "--on", "2024-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["in_laundry"] == 1
    assert payload["issue_rows"][0]["status"] == "exchanged"
    assert run(db, "--json", "uniform", "issues", "--person", "GD01") == 0
    assert json.loads(capsys.readouterr().out)["count"] == 2
    assert run(db, "--json", "uniform", "show-issue", "UNIS0002") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["payment_rows"][0]["method"] == "transfer"
    assert payload["payment_rows"][0]["amount_cents"] == 5000
    assert run(db, "--json", "uniform", "laundry", "--status", "in_laundry") == 0
    payload = json.loads(capsys.readouterr().out)
    assert [row["code"] for row in payload["laundry"]] == ["LAUN0001"]
    assert run(db, "--json", "uniform", "due", "--on", "2024-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["laundry_ready"] == ["LAUN0001"]
    assert payload["charges_outstanding"] == []
    assert run(db, "--json", "uniform", "report", "--on", "2024-06-06") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["refunds_cents"] == 4000
    assert payload["charges_assessed_cents"] == 2000
    assert payload["open_issues"] == 0

    # Once she has left, nothing more is issued to her.
    assert (
        run(
            db,
            *actor,
            "uniform",
            "add",
            "--kind",
            "tie",
            "--size",
            "OS",
            "--replacement",
            "15",
            "--deposit",
            "0",
            "--stock",
            "5",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, *actor, "person", "status", "GD01", "left") == 0
    capsys.readouterr()
    assert run(db, *actor, "uniform", "issue", "UNIF0003", "GD01") == 1
    capsys.readouterr()
