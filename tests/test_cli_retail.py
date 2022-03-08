"""End-to-end CLI: stock the cafe, sell tea, cash up."""

from pathlib import Path

import pytest
from test_store_cli import run


def actor(db: Path, *args: str) -> int:
    return run(db, "--actor", "A. Signalman", *args)


def test_shop_via_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db = tmp_path / "line.db"
    assert run(db, "init") == 0
    assert actor(db, "station", "add", "ALP", "Alport", "--milepost-km", "0") == 0
    assert (
        actor(
            db,
            "shop",
            "product-add",
            "TEA",
            "Pot of tea",
            "--category",
            "drink",
            "--station",
            "ALP",
            "--price",
            "3.50",
            "--cost",
            "0.80",
            "--reorder-level",
            "10",
        )
        == 0
    )
    assert actor(db, "shop", "receive", "TEA", "50", "--on", "2026-06-06") == 0
    assert (
        actor(
            db, "shop", "sale", "ALP", "TEA:2", "--method", "cash", "--on", "2026-06-06"
        )
        == 0
    )
    assert run(db, "shop", "products", "--station", "ALP") == 0
    assert run(db, "shop", "sales", "--station", "ALP") == 0
    assert (
        actor(
            db,
            "shop",
            "adjust",
            "TEA",
            "-1",
            "--reason",
            "spilt",
            "--wastage",
            "--on",
            "2026-06-06",
        )
        == 0
    )
    assert (
        actor(db, "shop", "cash-up", "ALP", "--date", "2026-06-06", "--counted", "7.00")
        == 0
    )
    assert run(db, "shop", "report", "--from", "2026-06-01", "--to", "2026-06-30") == 0
    assert actor(db, "shop", "refund", "SALE0001", "--on", "2026-06-07") == 0
    assert actor(db, "shop", "reprice", "TEA", "--price", "3.75") == 0
    assert actor(db, "shop", "product-status", "TEA", "retired") == 0
    # Bad sale line format is unusable input.
    assert actor(db, "shop", "sale", "ALP", "TEA") == 2
