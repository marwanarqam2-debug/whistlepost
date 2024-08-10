import json
from pathlib import Path

import pytest
from test_store_cli import run


def _json(db: Path, capsys: pytest.CaptureFixture[str], *args: str) -> dict:
    assert run(db, "--json", *args) == 0, args
    return json.loads(capsys.readouterr().out)


def _setup(db: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert run(db, "init") == 0
    capsys.readouterr()
    for args in (
        ("customer", "add", "Keen Collector", "--code", "KEEN"),
        (
            "auction",
            "sale-add",
            "Summer Railwayana Sale",
            "--venue",
            "Alport Goods Shed",
            "--sale-on",
            "2024-07-04",
            "--buyer-premium",
            "15",
            "--seller-commission",
            "10",
            "--lot-fee",
            "2.00",
            "--on",
            "2024-06-01",
        ),
        (
            "auction",
            "lot-add",
            "AUC0001",
            "--title",
            "GWR cabside numberplate 7802",
            "--seller",
            "Estate of J. Hart",
            "--category",
            "nameplate",
            "--estimate-low",
            "400.00",
            "--estimate-high",
            "600.00",
            "--reserve",
            "300.00",
            "--condition",
            "excellent",
            "--provenance",
            "Removed at Swindon, 1964",
            "--on",
            "2024-06-01",
        ),
        (
            "auction",
            "lot-add",
            "AUC0001",
            "--title",
            "Excursion poster",
            "--seller",
            "Mrs Bell",
            "--category",
            "poster",
            "--estimate-low",
            "100.00",
            "--estimate-high",
            "150.00",
            "--reserve",
            "120.00",
            "--on",
            "2024-06-01",
        ),
        (
            "auction",
            "lot-add",
            "AUC0001",
            "--title",
            "Withdrawn sign",
            "--seller",
            "Mrs Bell",
            "--category",
            "sign",
            "--estimate-low",
            "50.00",
            "--estimate-high",
            "80.00",
            "--on",
            "2024-06-01",
        ),
    ):
        assert run(db, "--actor", "A", *args) == 0, args
        capsys.readouterr()


def test_auction_cli_flow(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    payload = _json(db, capsys, "auction", "increments")
    assert payload["bands"][0]["increment_cents"] == 100
    assert payload["bands"][-1]["increment_cents"] == 25_000

    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "lot-withdraw",
            "LOT0003",
            "--reason",
            "seller changed mind",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db, "--actor", "A", "auction", "lot-return", "LOT0003", "--on", "2024-06-02"
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "sale-terms",
            "AUC0001",
            "--payment-due-days",
            "7",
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
            "auction",
            "sale-catalogue",
            "AUC0001",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    # A reserve move after cataloguing needs a second person.
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "lot-reserve",
            "LOT0001",
            "--reserve",
            "280.00",
            "--reason",
            "quiet word",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "B",
            "auction",
            "lot-reserve",
            "LOT0001",
            "--reserve",
            "280.00",
            "--reason",
            "seller instructed",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    for args in (
        (
            "auction",
            "bidder-add",
            "AUC0001",
            "--name",
            "Keen Collector",
            "--customer",
            "KEEN",
            "--email",
            "keen@example.com",
            "--on",
            "2024-06-01",
        ),
        (
            "auction",
            "bidder-add",
            "AUC0001",
            "--name",
            "Floor Fred",
            "--paddle",
            "9",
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
            "auction",
            "bidder-status",
            "BDR0002",
            "suspended",
            "--reason",
            "check pending",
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
            "auction",
            "bidder-status",
            "BDR0002",
            "registered",
            "--reason",
            "check cleared",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--actor", "A", "auction", "sale-open", "AUC0001", "--on", "2024-07-04")
        == 0
    )
    capsys.readouterr()
    # Absentee maximum $500 enters at the $200 opening; a $300 floor
    # bid is auto-raised over to $325.
    assert (
        run(
            db,
            "--actor",
            "A",
            "--json",
            "auction",
            "bid-add",
            "LOT0001",
            "--bidder",
            "BDR0001",
            "--max",
            "500.00",
            "--on",
            "2024-07-04",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["standing_cents"] == 20_000
    assert (
        run(
            db,
            "--actor",
            "A",
            "--json",
            "auction",
            "bid-add",
            "LOT0001",
            "--bidder",
            "BDR0002",
            "--amount",
            "300.00",
            "--on",
            "2024-07-04",
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["leading"] is False
    assert payload["standing_cents"] == 32_500
    assert payload["reserve_met"] is True
    payload = _json(db, capsys, "auction", "bid-list", "--lot", "LOT0001")
    assert [row["kind"] for row in payload["bids"]] == [
        "absentee",
        "floor",
        "proxy",
    ]
    assert all("max_cents" not in row for row in payload["bids"])

    for lot in ("LOT0001", "LOT0002"):
        assert (
            run(db, "--actor", "A", "auction", "lot-hammer", lot, "--on", "2024-07-04")
            == 0
        )
        capsys.readouterr()
    payload = _json(db, capsys, "auction", "lot-show", "LOT0001", "--on", "2024-07-04")
    assert payload["status"] == "sold"
    assert payload["hammer_cents"] == 32_500
    assert payload["buyer_total_cents"] == 37_375
    assert payload["seller_proceeds_cents"] == 29_050
    payload = _json(
        db,
        capsys,
        "auction",
        "lot-list",
        "--sale",
        "AUC0001",
        "--status",
        "unsold",
        "--on",
        "2024-07-04",
    )
    assert [row["code"] for row in payload["lots"]] == ["LOT0002"]
    assert (
        run(
            db, "--actor", "A", "auction", "sale-close", "AUC0001", "--on", "2024-07-04"
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "payment-add",
            "LOT0001",
            "--amount",
            "200.00",
            "--method",
            "card",
            "--on",
            "2024-07-04",
        )
        == 0
    )
    capsys.readouterr()
    # Collection waits for payment in full.
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "lot-collect",
            "LOT0001",
            "--on",
            "2024-07-04",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "payment-add",
            "LOT0001",
            "--amount",
            "173.75",
            "--on",
            "2024-07-05",
        )
        == 0
    )
    capsys.readouterr()
    payload = _json(db, capsys, "auction", "payment-list", "--sale", "AUC0001")
    assert payload["count"] == 2
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "lot-collect",
            "LOT0001",
            "--on",
            "2024-07-05",
        )
        == 0
    )
    capsys.readouterr()
    # The closer cannot record the payout; a second person can.
    assert (
        run(
            db, "--actor", "A", "auction", "payout-add", "LOT0001", "--on", "2024-07-05"
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "B",
            "auction",
            "payout-add",
            "LOT0001",
            "--reference",
            "BACS-1",
            "--on",
            "2024-07-05",
        )
        == 0
    )
    capsys.readouterr()
    payload = _json(db, capsys, "auction", "payout-list", "--lot", "LOT0001")
    assert payload["payouts"][0]["amount_cents"] == 29_050
    assert (
        run(
            db, "--actor", "A", "auction", "lot-return", "LOT0002", "--on", "2024-07-05"
        )
        == 0
    )
    capsys.readouterr()
    payload = _json(
        db,
        capsys,
        "auction",
        "bidder-list",
        "--sale",
        "AUC0001",
        "--on",
        "2024-07-05",
    )
    assert payload["count"] == 2
    payload = _json(
        db,
        capsys,
        "auction",
        "bidder-show",
        "BDR0001",
        "--on",
        "2024-07-05",
    )
    assert payload["lots_won"] == 1
    assert payload["outstanding_cents"] == 0
    payload = _json(db, capsys, "auction", "sale-list", "--on", "2024-07-05")
    assert payload["count"] == 1
    payload = _json(db, capsys, "auction", "sale-show", "AUC0001", "--on", "2024-07-05")
    assert payload["status"] == "closed"
    assert len(payload["lot_list"]) == 3
    payload = _json(
        db,
        capsys,
        "auction",
        "report",
        "--sale",
        "AUC0001",
        "--on",
        "2024-07-05",
    )
    assert payload["hammer_cents"] == 32_500
    assert payload["sell_through_percent"] == 50.0
    payload = _json(db, capsys, "auction", "report", "--on", "2024-07-05")
    assert payload["sales"] == 1
    payload = _json(db, capsys, "auction", "due", "--on", "2024-08-01")
    assert payload["count"] == 0
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "sale-settle",
            "AUC0001",
            "--on",
            "2024-07-06",
        )
        == 0
    )
    capsys.readouterr()
    # A second sale can be cancelled before it opens.
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "sale-add",
            "Autumn Sale",
            "--venue",
            "Alport Goods Shed",
            "--sale-on",
            "2024-10-03",
            "--on",
            "2024-07-06",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "sale-cancel",
            "AUC0002",
            "--reason",
            "venue unavailable",
            "--on",
            "2024-07-06",
        )
        == 0
    )
    capsys.readouterr()


def test_auction_cli_errors(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    db = tmp_path / "line.db"
    _setup(db, capsys)
    # Unknown references and bad input are exit 2; conflicts exit 1.
    assert run(db, "auction", "sale-show", "AUC9999") == 2
    capsys.readouterr()
    assert (
        run(
            db,
            "auction",
            "sale-add",
            "No Actor Sale",
            "--venue",
            "Shed",
            "--sale-on",
            "2024-08-01",
            "--on",
            "2024-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "lot-add",
            "AUC0001",
            "--title",
            "Bad category",
            "--seller",
            "Mrs Bell",
            "--category",
            "locomotive",
            "--estimate-low",
            "10.00",
            "--estimate-high",
            "20.00",
            "--on",
            "2024-06-01",
        )
        == 2
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "lot-add",
            "AUC0001",
            "--title",
            "Duplicate number",
            "--seller",
            "Mrs Bell",
            "--category",
            "book",
            "--estimate-low",
            "10.00",
            "--estimate-high",
            "20.00",
            "--lot-number",
            "1",
            "--on",
            "2024-06-01",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "bidder-add",
            "AUC0001",
            "--name",
            "Keen Collector",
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
            "auction",
            "sale-catalogue",
            "AUC0001",
            "--on",
            "2024-06-01",
        )
        == 0
    )
    capsys.readouterr()
    assert (
        run(db, "--actor", "A", "auction", "sale-open", "AUC0001", "--on", "2024-07-04")
        == 0
    )
    capsys.readouterr()
    # Below the $200 opening price is a conflict, not bad input.
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "bid-add",
            "LOT0001",
            "--bidder",
            "BDR0001",
            "--amount",
            "100.00",
            "--on",
            "2024-07-04",
        )
        == 1
    )
    capsys.readouterr()
    assert (
        run(
            db,
            "--actor",
            "A",
            "auction",
            "bid-add",
            "LOT0001",
            "--bidder",
            "BDR0001",
            "--amount",
            "not-money",
            "--on",
            "2024-07-04",
        )
        == 2
    )
    capsys.readouterr()
    payload = _json(
        db,
        capsys,
        "auction",
        "lot-list",
        "--category",
        "nameplate",
        "--on",
        "2024-07-04",
    )
    assert payload["count"] == 1
