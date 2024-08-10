import json
from pathlib import Path

import pytest
from test_store_cli import run


def test_education_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        ("person", "add", "EDU01", "Eve Education"),
        ("person", "add", "FAC01", "Fay Facilitator"),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "programme-add",
            "KS2-STEAM",
            "Steam and Industry",
            "--band",
            "primary",
            "--capacity",
            "30",
            "--duration-minutes",
            "180",
            "--price",
            "6.50",
            "--extra-adult",
            "5.00",
            "--station",
            "ALP",
            "--requires-train",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "book",
            "KS2-STEAM",
            "Alport Primary",
            "--visit-on",
            "2024-07-10",
            "--pupils",
            "24",
            "--adults",
            "3",
            "--lead-teacher",
            "Ms Hart",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "education", "show", "EDU0001", "--on", "2024-06-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["fee_cents"] == 15_600
    assert payload["deposit_due_cents"] == 3900
    assert payload["ready_to_confirm"] is False
    # Confirmation is gated until the paperwork, lead, ride and deposit land.
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "status",
            "EDU0001",
            "provisional",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "status",
            "EDU0001",
            "confirmed",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    for args in (
        (
            "education",
            "risk",
            "EDU0001",
            "--sent",
            "2024-06-02",
            "--ack",
            "2024-06-05",
            "--on",
            "2024-06-01",
        ),
        (
            "education",
            "safeguarding",
            "EDU0001",
            "--person",
            "EDU01",
            "--on",
            "2024-06-01",
        ),
        (
            "education",
            "session-add",
            "EDU0001",
            "--kind",
            "train_ride",
            "--title",
            "Return to Bexhill",
            "--start",
            "10:15",
            "--duration-minutes",
            "45",
            "--facilitator",
            "FAC01",
            "--on",
            "2024-06-01",
        ),
        (
            "education",
            "session-add",
            "EDU0001",
            "--kind",
            "lunch",
            "--title",
            "Lunch",
            "--start",
            "11:00",
            "--duration-minutes",
            "30",
            "--room",
            "Waiting room",
            "--room-capacity",
            "40",
            "--on",
            "2024-06-01",
        ),
        (
            "education",
            "pay",
            "EDU0001",
            "--kind",
            "deposit",
            "--amount",
            "39.00",
            "--method",
            "bank",
            "--reference",
            "DEP-1",
            "--on",
            "2024-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "status",
            "EDU0001",
            "confirmed",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "education", "list", "--status", "confirmed") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 1
    assert payload["visits"][0]["balance_cents"] == 11_700
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "pay",
            "EDU0001",
            "--kind",
            "balance",
            "--amount",
            "117.00",
            "--on",
            "2024-07-10",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "status",
            "EDU0001",
            "completed",
            "--on",
            "2024-07-10",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "feedback",
            "EDU0001",
            "--rating",
            "5",
            "--would-return",
            "--teacher",
            "Ms Hart",
            "--notes",
            "signal box was the highlight",
            "--on",
            "2024-07-10",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "education", "report", "--on", "2024-06-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["pupils_reached"] == 24
    assert payload["collected_cents"] == 15_600
    assert payload["average_rating"] == 5.0
    assert run(db, "--json", "education", "programme-list", "--band", "primary") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["programmes"][0]["code"] == "KS2-STEAM"


def test_education_cli_cancellation_and_errors(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    for args in (
        ("station", "add", "ALP", "Alport", "--milepost-km", "0"),
        (
            "education",
            "programme-add",
            "EY-SENSES",
            "Senses",
            "--band",
            "early_years",
            "--capacity",
            "20",
            "--duration-minutes",
            "90",
            "--price",
            "4.00",
            "--station",
            "ALP",
        ),
        (
            "education",
            "book",
            "EY-SENSES",
            "Little Acorns",
            "--visit-on",
            "2024-07-10",
            "--pupils",
            "12",
            "--adults",
            "3",
            "--on",
            "2024-06-01",
        ),
        (
            "education",
            "pay",
            "EDU0001",
            "--kind",
            "deposit",
            "--amount",
            "12.00",
            "--on",
            "2024-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()
    # Bad money and unknown visits are unusable input / negative answers.
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "pay",
            "EDU0001",
            "--kind",
            "balance",
            "--amount",
            "1.005",
        )
        == 2
    )
    capsys.readouterr()
    assert run(db, "education", "show", "EDU9999") == 2  # unknown reference
    capsys.readouterr()
    # Cancelling 20 days out keeps the deposit; refunding it is refused
    # because nothing above the retained share was paid.
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "status",
            "EDU0001",
            "cancelled",
            "--reason",
            "nursery closed",
            "--on",
            "2024-06-20",
        )
        == 0
    )
    capsys.readouterr()
    assert run(db, "--json", "education", "show", "EDU0001") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["retained_cents"] == 1200
    assert payload["refund_due_cents"] == 0
    assert (
        run(
            db,
            "--actor",
            "A",
            "education",
            "refund",
            "EDU0001",
            "--amount",
            "12.00",
            "--reason",
            "please",
            "--on",
            "2024-06-21",
        )
        == 1
    )
    capsys.readouterr()
    assert run(db, "--json", "education", "due", "--on", "2024-06-21") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["refunds_due"] == []
