from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import billing, parking
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 6)


def make_park(store: Store) -> dict:
    return parking.add_park(
        store,
        ACTOR,
        code="ALP-P",
        station_ref="ALP",
        name="Alport station car park",
        capacity=10,
        accessible_bays=2,
        ev_bays=1,
        daily_rate_cents=600,
        overstay_hourly_cents=200,
        max_stay_hours=8,
    )


def test_bay_split_and_exact_payment(line_store: Store) -> None:
    park = make_park(line_store)
    assert park["standard_bays"] == 7
    with pytest.raises(ValidationError):  # accessible needs a badge
        parking.enter(
            line_store,
            ACTOR,
            park_ref="ALP-P",
            vehicle_reg="AB12CDE",
            on=ON,
            entered_minutes=540,
            bay_kind="accessible",
        )
    stay = parking.enter(
        line_store,
        ACTOR,
        park_ref="ALP-P",
        vehicle_reg="ab12 cde",
        on=ON,
        entered_minutes=540,
    )
    assert stay["vehicle_reg"] == "AB12CDE"
    with pytest.raises(ConflictError):  # one car, one bay
        parking.enter(
            line_store,
            ACTOR,
            park_ref="ALP-P",
            vehicle_reg="AB12CDE",
            on=ON,
            entered_minutes=600,
        )
    with pytest.raises(ConflictError):  # 10 hours: 600 + 2*200 owed
        parking.leave(
            line_store, ACTOR, stay["code"], left_minutes=1140, paid_cents=600
        )
    left = parking.leave(
        line_store, ACTOR, stay["code"], left_minutes=1140, paid_cents=1000
    )
    assert left["overstay_hours"] == 2
    assert left["fee_cents"] == 1000
    occupancy = parking.occupancy(line_store, "ALP-P", on=ON)
    assert occupancy["revenue_cents"] == 1000


def test_permits_park_free_but_take_a_bay(line_store: Store) -> None:
    make_park(line_store)
    customer = billing.add_customer(line_store, ACTOR, name="Season Holder")
    permit = parking.sell_permit(
        line_store,
        ACTOR,
        park_ref="ALP-P",
        vehicle_reg="XY99ZZZ",
        holder="Season Holder",
        kind="season",
        from_on=date(2024, 4, 1),
        to_on=date(2024, 10, 31),
        fee_cents=12_000,
        customer_ref=customer["code"],
        on=date(2024, 4, 1),
    )
    assert permit["invoice"] is not None
    with pytest.raises(ConflictError):  # one live permit per reg per park
        parking.sell_permit(
            line_store,
            ACTOR,
            park_ref="ALP-P",
            vehicle_reg="XY99ZZZ",
            holder="Season Holder",
            kind="season",
            from_on=date(2024, 5, 1),
            to_on=date(2024, 6, 1),
        )
    stay = parking.enter(
        line_store,
        ACTOR,
        park_ref="ALP-P",
        vehicle_reg="XY99ZZZ",
        on=ON,
        entered_minutes=540,
    )
    assert stay["permit"] == permit["code"]
    left = parking.leave(
        line_store, ACTOR, stay["code"], left_minutes=1020, paid_cents=0
    )
    assert left["fee_cents"] == 0
    report = parking.parking_report(
        line_store, from_date=date(2024, 4, 1), to_date=date(2024, 10, 31)
    )
    assert report["permit_fees_cents"] == 12_000
    assert report["permit_stays"] == 1


def test_full_standard_bays_do_not_spill(line_store: Store) -> None:
    parking.add_park(
        line_store,
        ACTOR,
        code="CIN-P",
        station_ref="CIN",
        name="Cinderford yard",
        capacity=3,
        accessible_bays=1,
        ev_bays=1,
        daily_rate_cents=400,
    )
    parking.enter(
        line_store,
        ACTOR,
        park_ref="CIN-P",
        vehicle_reg="AA11AAA",
        on=ON,
        entered_minutes=540,
    )
    with pytest.raises(ConflictError):  # standard full, others reserved
        parking.enter(
            line_store,
            ACTOR,
            park_ref="CIN-P",
            vehicle_reg="BB22BBB",
            on=ON,
            entered_minutes=550,
        )
    ev = parking.enter(
        line_store,
        ACTOR,
        park_ref="CIN-P",
        vehicle_reg="EV33EVV",
        on=ON,
        entered_minutes=560,
        bay_kind="ev",
        electric=True,
    )
    assert ev["bay_kind"] == "ev"
    with pytest.raises(ConflictError):  # cars still inside
        parking.set_park_status(line_store, ACTOR, "CIN-P", status="closed")
