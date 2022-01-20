"""Shared fixtures: a fresh database and a small two-station line."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from whistlepost import line
from whistlepost.store import Store

ACTOR = "A. Signalman"


@pytest.fixture()
def store(tmp_path: Path) -> Iterator[Store]:
    with Store(tmp_path / "line.db", create=True) as db:
        yield db


@pytest.fixture()
def line_store(store: Store) -> Store:
    """Alport (0km, loop/water/coal) — Bexhill Road (6.4km) — Cinderford."""
    line.add_station(
        store,
        ACTOR,
        code="ALP",
        name="Alport",
        milepost_m=0,
        platforms=2,
        has_loop=True,
        has_water=True,
        has_coal=True,
        opened_year=1874,
    )
    line.add_station(
        store,
        ACTOR,
        code="BEX",
        name="Bexhill Road",
        milepost_m=6400,
        has_loop=True,
        has_water=True,
    )
    line.add_station(store, ACTOR, code="CIN", name="Cinderford", milepost_m=11800)
    line.add_section(
        store,
        ACTOR,
        code="S1",
        from_station="ALP",
        to_station="BEX",
        length_m=6400,
        gradient_denominator=75,
        speed_limit_kmh=40,
    )
    line.add_section(
        store,
        ACTOR,
        code="S2",
        from_station="BEX",
        to_station="CIN",
        length_m=5500,
        gradient_denominator=50,
        speed_limit_kmh=25,
    )
    return store
