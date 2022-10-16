from datetime import timedelta

import pytest
from conftest import ACTOR
from test_tickets import setup_train
from test_trains import ON

from whistlepost import line, parcels, trains
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

BEFORE = ON - timedelta(days=3)


def accept(store: Store, **kw: object) -> dict:
    args: dict = {
        "sender_name": "Mrs Hartley",
        "recipient_name": "Cinderford Cafe",
        "from_station": "ALP",
        "to_station": "CIN",
        "description": "box of jam jars",
        "weight_g": 8_000,
        "amount_cents": 940,  # 700 band + 12 started km x 20
        "on": BEFORE,
    }
    args.update(kw)
    return parcels.accept_parcel(store, ACTOR, **args)  # type: ignore[arg-type]


def test_quote_bands_and_surcharges() -> None:
    quote = parcels.quote_charge_cents(
        weight_g=1_500,
        distance_m=6_400,
        kind="standard",
        declared_value_cents=0,
    )
    assert quote["base_cents"] == 400
    assert quote["distance_cents"] == 140  # 7 started km
    assert quote["charge_cents"] == 540
    fragile = parcels.quote_charge_cents(
        weight_g=30_000,
        distance_m=11_900,
        kind="fragile",
        declared_value_cents=0,
    )
    assert fragile["base_cents"] == 1_800
    assert fragile["surcharge_cents"] == (1_800 + 240) // 2
    valuable = parcels.quote_charge_cents(
        weight_g=500,
        distance_m=5_500,
        kind="valuable",
        declared_value_cents=100_000,
    )
    assert valuable["surcharge_cents"] == 2_000  # 2% beats the minimum
    with pytest.raises(ValidationError):  # valuable needs a declared value
        parcels.quote_charge_cents(
            weight_g=500,
            distance_m=5_500,
            kind="valuable",
            declared_value_cents=0,
        )
    with pytest.raises(ValidationError):  # over the hand-carry limit
        parcels.quote_charge_cents(
            weight_g=50_001,
            distance_m=5_500,
            kind="standard",
            declared_value_cents=0,
        )
    with pytest.raises(ValidationError):
        parcels.quote_charge_cents(
            weight_g=500,
            distance_m=5_500,
            kind="live",
            declared_value_cents=0,
        )


def test_accept_load_arrive_collect(line_store: Store) -> None:
    setup_train(line_store)
    parcel = accept(line_store)
    assert parcel["code"] == "PAR0001"
    assert parcel["distance_m"] == 11_900
    assert parcel["status"] == "accepted"
    with pytest.raises(ValidationError):  # exact payment only
        accept(line_store, amount_cents=900)
    with pytest.raises(ConflictError):  # cannot collect before arrival
        parcels.collect_parcel(
            line_store,
            ACTOR,
            parcel_ref="PAR0001",
            collected_by="Cinderford Cafe",
            on=ON,
        )
    loaded = parcels.load_parcel(
        line_store, ACTOR, parcel_ref="PAR0001", service_ref="2A01", on=ON
    )
    assert loaded["status"] == "loaded" and loaded["service"] == "2A01"
    with pytest.raises(ConflictError):  # already loaded
        parcels.load_parcel(
            line_store,
            ACTOR,
            parcel_ref="PAR0001",
            service_ref="2A01",
            on=ON,
        )
    arrived = parcels.arrive_parcel(line_store, ACTOR, parcel_ref="PAR0001", on=ON)
    assert arrived["storage_due_cents"] == 0
    # Four days on the shelf: two grace, two at 150.
    late = ON + timedelta(days=4)
    shown = parcels.show_parcel(line_store, "PAR0001", on=late)
    assert shown["storage_due_cents"] == 300
    assert [e["event"] for e in shown["events"]] == [
        "accepted",
        "loaded",
        "arrived",
    ]
    with pytest.raises(ValidationError):  # storage must be exact
        parcels.collect_parcel(
            line_store,
            ACTOR,
            parcel_ref="PAR0001",
            collected_by="Cinderford Cafe",
            amount_cents=150,
            on=late,
        )
    collected = parcels.collect_parcel(
        line_store,
        ACTOR,
        parcel_ref="PAR0001",
        collected_by="Cinderford Cafe",
        amount_cents=300,
        on=late,
    )
    assert collected["status"] == "collected"
    assert collected["storage_fee_cents"] == 300
    with pytest.raises(NotFoundError):
        parcels.show_parcel(line_store, "PAR9999")


def test_load_direction_and_perishable_deadline(line_store: Store) -> None:
    setup_train(line_store)
    # 2A01 runs ALP -> CIN; a CIN -> ALP parcel cannot ride it.
    backwards = accept(
        line_store,
        from_station="CIN",
        to_station="ALP",
        sender_name="Cinderford Cafe",
        recipient_name="Mrs Hartley",
    )
    with pytest.raises(ConflictError):
        parcels.load_parcel(
            line_store,
            ACTOR,
            parcel_ref=backwards["code"],
            service_ref="2A01",
            on=ON,
        )
    # Perishable accepted three days before the train is too old.
    stale = accept(
        line_store,
        kind="perishable",
        amount_cents=940 + 200,
        description="cream for the cafe",
    )
    with pytest.raises(ConflictError):
        parcels.load_parcel(
            line_store,
            ACTOR,
            parcel_ref=stale["code"],
            service_ref="2A01",
            on=ON,
        )
    fresh = accept(
        line_store,
        kind="perishable",
        amount_cents=940 + 200,
        description="more cream",
        on=ON - timedelta(days=1),
    )
    loaded = parcels.load_parcel(
        line_store,
        ACTOR,
        parcel_ref=fresh["code"],
        service_ref="2A01",
        on=ON,
    )
    assert loaded["status"] == "loaded"


def test_valuable_recipient_and_lost_compensation(line_store: Store) -> None:
    setup_train(line_store)
    parcel = accept(
        line_store,
        kind="valuable",
        weight_g=1_000,
        declared_value_cents=80_000,
        amount_cents=400 + 240 + 1_600,
        recipient_name="Miss Prior",
        description="silver teapot",
    )
    parcels.load_parcel(
        line_store,
        ACTOR,
        parcel_ref=parcel["code"],
        service_ref="2A01",
        on=ON,
    )
    parcels.arrive_parcel(line_store, ACTOR, parcel_ref=parcel["code"], on=ON)
    with pytest.raises(ConflictError):  # only the named recipient
        parcels.collect_parcel(
            line_store,
            ACTOR,
            parcel_ref=parcel["code"],
            collected_by="A Stranger",
            on=ON,
        )
    done = parcels.collect_parcel(
        line_store,
        ACTOR,
        parcel_ref=parcel["code"],
        collected_by="miss prior",
        on=ON,
    )
    assert done["status"] == "collected"
    lost = accept(
        line_store,
        kind="valuable",
        weight_g=1_000,
        declared_value_cents=90_000,
        amount_cents=400 + 240 + 1_800,
        description="gold watch",
    )
    marked = parcels.mark_lost(
        line_store,
        ACTOR,
        parcel_ref=lost["code"],
        reason="van searched twice, not found",
        on=ON,
    )
    assert marked["compensation_cents"] == 50_000  # capped
    assert marked["refund_cents"] == 2_440


def test_return_dispose_and_overdue(line_store: Store) -> None:
    setup_train(line_store)
    unshipped = accept(line_store)
    returned = parcels.return_parcel(
        line_store,
        ACTOR,
        parcel_ref=unshipped["code"],
        reason="sender changed her mind",
        on=BEFORE,
    )
    assert returned["refund_cents"] == 940  # never carried: full refund
    shipped = accept(line_store, description="second box")
    parcels.load_parcel(
        line_store,
        ACTOR,
        parcel_ref=shipped["code"],
        service_ref="2A01",
        on=ON,
    )
    parcels.arrive_parcel(line_store, ACTOR, parcel_ref=shipped["code"], on=ON)
    with pytest.raises(ConflictError):  # too soon to dispose
        parcels.dispose_parcel(
            line_store,
            ACTOR,
            parcel_ref=shipped["code"],
            reason="unclaimed",
            on=ON + timedelta(days=10),
        )
    overdue = parcels.overdue_parcels(line_store, on=ON + timedelta(days=10))
    assert [p["code"] for p in overdue] == [shipped["code"]]
    assert overdue[0]["shelf_days"] == 10
    assert overdue[0]["disposable"] is False
    assert overdue[0]["storage_due_cents"] == 8 * 150
    disposed = parcels.dispose_parcel(
        line_store,
        ACTOR,
        parcel_ref=shipped["code"],
        reason="unclaimed after a month",
        on=ON + timedelta(days=31),
    )
    assert disposed["status"] == "disposed"
    half = accept(line_store, description="third box")
    parcels.load_parcel(
        line_store, ACTOR, parcel_ref=half["code"], service_ref="2A01", on=ON
    )
    back = parcels.return_parcel(
        line_store,
        ACTOR,
        parcel_ref=half["code"],
        reason="recipient refused it",
        on=ON,
    )
    assert back["refund_cents"] == 470  # carried: half kept


def test_closed_station_and_same_station(line_store: Store) -> None:
    with pytest.raises(ValidationError):
        accept(line_store, to_station="ALP")
    line.set_section_status(line_store, ACTOR, "S2", "restricted")
    line.set_station_status(line_store, ACTOR, "CIN", "closed")
    with pytest.raises(ConflictError):
        accept(line_store)


def test_cancelled_service_takes_nothing(line_store: Store) -> None:
    setup_train(line_store)
    parcel = accept(line_store)
    trains.set_service_status(line_store, ACTOR, "2A01", "cancelled", on=ON)
    with pytest.raises(ConflictError):
        parcels.load_parcel(
            line_store,
            ACTOR,
            parcel_ref=parcel["code"],
            service_ref="2A01",
            on=ON,
        )


def test_list_shelf_and_report(line_store: Store) -> None:
    setup_train(line_store)
    first = accept(line_store)
    accept(line_store, description="second box", kind="fragile", amount_cents=940 + 470)
    parcels.load_parcel(
        line_store,
        ACTOR,
        parcel_ref=first["code"],
        service_ref="2A01",
        on=ON,
    )
    parcels.arrive_parcel(line_store, ACTOR, parcel_ref=first["code"], on=ON)
    shelf = parcels.list_parcels(line_store, station="CIN", on=ON)
    assert [p["code"] for p in shelf] == [first["code"]]
    waiting = parcels.list_parcels(line_store, station="ALP", on=ON)
    assert len(waiting) == 1 and waiting[0]["kind"] == "fragile"
    with pytest.raises(ValidationError):
        parcels.list_parcels(line_store, status="vanished")
    report = parcels.parcel_report(line_store, from_date=BEFORE, to_date=ON)
    assert report["parcels"] == 2
    assert report["charges_cents"] == 940 + 1_410
    assert report["by_status"] == {"arrived": 1, "accepted": 1}
    assert report["by_route"][0]["route"] == "ALP-CIN"
    assert report["average_transit_days"] == 3.0
    with pytest.raises(ValidationError):
        parcels.parcel_report(line_store, from_date=ON, to_date=BEFORE)
