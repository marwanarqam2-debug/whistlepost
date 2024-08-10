from datetime import date, datetime, timedelta

import pytest
from conftest import ACTOR

from whistlepost import crew, detonators, signalling, stock, weather
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store


def at(day: int, hour: int, minute: int = 0, month: int = 9) -> datetime:
    return datetime(2024, month, day, hour, minute)


def setup_people(store: Store) -> None:
    for code, name, role in (
        ("SM01", "Sue Master", "station_master"),
        ("SM02", "Second Master", "station_master"),
        ("SG01", "Sid Signalman", "signalman"),
        ("KP01", "Kim Keeper", "signalman"),
        ("GD01", "Gail Guard", "guard"),
        ("DR01", "Dan Driver", "driver"),
        ("SH01", "Sam Shedhand", None),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
        if role is not None:
            crew.grant_competency(
                store,
                ACTOR,
                code,
                role=role,
                assessed_on=date(2024, 1, 1),
                expires_on=date(2025, 6, 1),
            )


def setup_book(store: Store) -> None:
    """One store, two batches: DETB0002 expires before DETB0001."""
    setup_people(store)
    stock.add_locomotive(
        store,
        ACTOR,
        number="7820",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=64_500,
        max_trailing_kg=200_000,
        max_speed_kmh=80,
        tractive_effort_deci_kn=1200,
        exam_due=date(2025, 12, 1),
        boiler_cert_expires=date(2025, 12, 1),
    )
    stock.set_locomotive_status(
        store, ACTOR, "7820", "operational", on=date(2024, 9, 1)
    )
    signalling.add_asset(
        store,
        ACTOR,
        code="ALPBOX",
        name="Alport box",
        kind="signal_box",
        station_ref="ALP",
        milepost_m=100,
        levers=20,
        registered_on=date(2024, 1, 1),
    )
    detonators.add_store(
        store,
        ACTOR,
        code="EXP1",
        name="Alport explosives store",
        station_ref="ALP",
        location="Cabinet 2, lamp room",
        keeper_ref="KP01",
        min_stock=24,
        capacity=500,
        at=at(1, 9),
    )
    detonators.receive_batch(
        store,
        ACTOR,
        store_ref="EXP1",
        supplier="Acme Pyro",
        supplier_batch="AP-100",
        quantity=100,
        manufactured_on=date(2024, 1, 15),
        expires_on=date(2028, 1, 15),
        received_by_ref="KP01",
        unit_cost_cents=250,
        at=at(1, 10),
    )
    detonators.receive_batch(
        store,
        ACTOR,
        store_ref="EXP1",
        supplier="Acme Pyro",
        supplier_batch="AP-90",
        quantity=50,
        manufactured_on=date(2023, 6, 1),
        expires_on=date(2025, 6, 1),
        received_by_ref="KP01",
        unit_cost_cents=200,
        at=at(1, 11),
    )


def issue_box(store: Store, quantity: int = 20, **kw: object) -> dict:
    args: dict = {
        "batch_ref": "DETB0002",
        "store_ref": "EXP1",
        "quantity": quantity,
        "issued_by_ref": "KP01",
        "signal_box_ref": "ALPBOX",
        "custodian_ref": "SG01",
        "at": at(2, 9),
    }
    args.update(kw)
    return detonators.issue(store, ACTOR, **args)  # type: ignore[arg-type]


def fog_observation(store: Store, visibility: int = 120) -> str:
    view = weather.record_observation(
        store,
        ACTOR,
        condition="fog",
        observed_on=date(2024, 9, 3),
        observed_min=360,
        station="ALP",
        visibility_m=visibility,
    )
    return str(view["code"])


def test_store_registration_rules(line_store: Store) -> None:
    setup_people(line_store)
    with pytest.raises(ConflictError, match="no live"):
        detonators.add_store(
            line_store,
            ACTOR,
            code="EXP1",
            name="Store",
            station_ref="ALP",
            location="Cabinet",
            keeper_ref="SH01",
            at=at(1, 9),
        )
    with pytest.raises(ValidationError, match="exceeds capacity"):
        detonators.add_store(
            line_store,
            ACTOR,
            code="EXP1",
            name="Store",
            station_ref="ALP",
            location="Cabinet",
            keeper_ref="KP01",
            min_stock=600,
            capacity=500,
            at=at(1, 9),
        )
    view = detonators.add_store(
        line_store,
        ACTOR,
        code="EXP1",
        name="Alport explosives store",
        station_ref="ALP",
        location="Cabinet 2",
        keeper_ref="KP01",
        at=at(1, 9),
    )
    assert view["low_stock"] is True
    assert view["shortfall"] == 24
    assert view["inspection_overdue"] is True
    assert view["compliant"] is False
    with pytest.raises(ConflictError, match="already exists"):
        detonators.add_store(
            line_store,
            ACTOR,
            code="EXP1",
            name="Again",
            station_ref="ALP",
            location="Cabinet 3",
            keeper_ref="KP01",
            at=at(1, 10),
        )
    with pytest.raises(ValidationError, match="actor is required"):
        detonators.add_store(
            line_store,
            None,
            code="EXP2",
            name="No actor",
            station_ref="ALP",
            location="Cabinet",
            keeper_ref="KP01",
            at=at(1, 10),
        )


def test_receive_batch_rules(line_store: Store) -> None:
    setup_book(line_store)
    view = detonators.show_batch(line_store, "DETB0001", at=at(2, 9))
    assert view["in_store"] == 100
    assert view["total_cost_cents"] == 25_000
    assert view["total_cost"] == "$250.00"
    assert view["unaccounted"] == 0
    # The same supplier batch cannot be booked in twice.
    with pytest.raises(ConflictError, match="already booked in"):
        detonators.receive_batch(
            line_store,
            ACTOR,
            store_ref="EXP1",
            supplier="Acme Pyro",
            supplier_batch="AP-100",
            quantity=10,
            manufactured_on=date(2024, 1, 15),
            expires_on=date(2028, 1, 15),
            received_by_ref="KP01",
            at=at(2, 10),
        )
    # Expired at the door, expiry before manufacture, future
    # manufacture and an incompetent receiver are all refused.
    for kw, error in (
        (
            {
                "supplier_batch": "OLD-1",
                "manufactured_on": date(2020, 1, 1),
                "expires_on": date(2024, 8, 1),
            },
            ConflictError,
        ),
        (
            {
                "supplier_batch": "BAD-1",
                "manufactured_on": date(2024, 6, 1),
                "expires_on": date(2024, 1, 1),
            },
            ValidationError,
        ),
        (
            {
                "supplier_batch": "FUT-1",
                "manufactured_on": date(2025, 1, 1),
                "expires_on": date(2028, 1, 1),
            },
            ValidationError,
        ),
    ):
        args: dict = {
            "store_ref": "EXP1",
            "supplier": "Acme Pyro",
            "quantity": 10,
            "received_by_ref": "KP01",
            "at": at(2, 10),
        }
        args.update(kw)
        with pytest.raises(error):
            detonators.receive_batch(line_store, ACTOR, **args)  # type: ignore[arg-type]
    with pytest.raises(ConflictError, match="no live"):
        detonators.receive_batch(
            line_store,
            ACTOR,
            store_ref="EXP1",
            supplier="Acme Pyro",
            supplier_batch="AP-101",
            quantity=10,
            manufactured_on=date(2024, 2, 1),
            expires_on=date(2028, 2, 1),
            received_by_ref="SH01",
            at=at(2, 10),
        )
    # Capacity is a hard wall: 150 on the shelf, 500 capacity.
    with pytest.raises(ConflictError, match="overfill"):
        detonators.receive_batch(
            line_store,
            ACTOR,
            store_ref="EXP1",
            supplier="Acme Pyro",
            supplier_batch="AP-200",
            quantity=400,
            manufactured_on=date(2024, 2, 1),
            expires_on=date(2028, 2, 1),
            received_by_ref="KP01",
            at=at(2, 10),
        )
    store_view = detonators.show_store(line_store, "EXP1", at=at(2, 9))
    assert store_view["on_shelf"] == 150
    assert store_view["usable_stock"] == 150
    assert store_view["low_stock"] is False
    assert store_view["stock_value_cents"] == 35_000
    # Earliest expiry first on the shelf listing.
    assert [s["batch"] for s in store_view["stock"]] == [
        "DETB0002",
        "DETB0001",
    ]


def test_issue_fefo_competency_and_destinations(line_store: Store) -> None:
    setup_book(line_store)
    # DETB0001 expires later: FEFO refuses it while DETB0002 sits there.
    with pytest.raises(ConflictError, match="earliest-expiry"):
        detonators.issue(
            line_store,
            ACTOR,
            batch_ref="DETB0001",
            store_ref="EXP1",
            quantity=10,
            issued_by_ref="KP01",
            person_ref="SG01",
            at=at(2, 9),
        )
    # More than the shelf holds, and more than one issue may carry.
    with pytest.raises(ConflictError, match="cannot issue 51"):
        issue_box(line_store, quantity=51)
    with pytest.raises(ValidationError, match="between 1 and 100"):
        issue_box(line_store, quantity=101)
    # Exactly one destination, with its custodian.
    with pytest.raises(ValidationError, match="exactly one destination"):
        detonators.issue(
            line_store,
            ACTOR,
            batch_ref="DETB0002",
            store_ref="EXP1",
            quantity=5,
            issued_by_ref="KP01",
            person_ref="SG01",
            locomotive_ref="7820",
            custodian_ref="DR01",
            at=at(2, 9),
        )
    with pytest.raises(ValidationError, match="needs its signalman"):
        detonators.issue(
            line_store,
            ACTOR,
            batch_ref="DETB0002",
            store_ref="EXP1",
            quantity=5,
            issued_by_ref="KP01",
            signal_box_ref="ALPBOX",
            at=at(2, 9),
        )
    # A guard does not take a signal box's stock; a shedhand takes none.
    with pytest.raises(ConflictError, match="signalman"):
        issue_box(line_store, custodian_ref="GD01")
    with pytest.raises(ConflictError, match="no live"):
        detonators.issue(
            line_store,
            ACTOR,
            batch_ref="DETB0002",
            store_ref="EXP1",
            quantity=5,
            issued_by_ref="KP01",
            person_ref="SH01",
            at=at(2, 9),
        )
    view = issue_box(line_store)
    assert view["code"] == "DETI0001"
    assert view["holder"] == "ALPBOX"
    assert view["outstanding"] == 20
    assert view["due_back_on"] == "2024-12-01"  # standing stock, 90 days
    batch = detonators.show_batch(line_store, "DETB0002", at=at(2, 10))
    assert batch["in_store"] == 30
    assert batch["issued"] == 20
    # Locomotive and personal issues carry their own due-back clocks.
    loco_issue = detonators.issue(
        line_store,
        ACTOR,
        batch_ref="DETB0002",
        store_ref="EXP1",
        quantity=12,
        issued_by_ref="KP01",
        locomotive_ref="7820",
        custodian_ref="DR01",
        at=at(2, 10),
    )
    assert loco_issue["holder"] == "7820"
    personal = detonators.issue(
        line_store,
        ACTOR,
        batch_ref="DETB0002",
        store_ref="EXP1",
        quantity=6,
        issued_by_ref="KP01",
        person_ref="GD01",
        purpose="protection",
        at=at(2, 11),
    )
    assert personal["due_back_on"] == "2024-09-09"
    overdue = detonators.show_issue(line_store, personal["code"], at=at(20, 9))
    assert overdue["overdue"] is True
    with pytest.raises(NotFoundError):
        detonators.show_issue(line_store, "DETI9999", at=at(2, 9))


def test_expired_stock_never_issued(line_store: Store) -> None:
    setup_book(line_store)
    detonators.receive_batch(
        line_store,
        ACTOR,
        store_ref="EXP1",
        supplier="Acme Pyro",
        supplier_batch="AP-SHORT",
        quantity=10,
        manufactured_on=date(2024, 3, 1),
        expires_on=date(2024, 10, 1),
        received_by_ref="KP01",
        at=at(2, 9),
    )
    # DETB0003 is now earliest expiry; after 1 Oct it is expired.
    with pytest.raises(ConflictError, match="never issued"):
        detonators.issue(
            line_store,
            ACTOR,
            batch_ref="DETB0003",
            store_ref="EXP1",
            quantity=5,
            issued_by_ref="KP01",
            person_ref="SG01",
            at=at(5, 9, month=10),
        )
    view = detonators.show_store(line_store, "EXP1", at=at(5, 9, month=10))
    assert view["expired_on_shelf"] == 10
    assert view["usable_stock"] == 150
    assert any("expired" in p for p in view["problems"])
    sweep = detonators.quarantine_expired(
        line_store, ACTOR, by_ref="KP01", at=at(5, 10, month=10)
    )
    assert sweep["swept"] == 10
    assert sweep["lots"][0]["reason"] == "expired"
    assert sweep["lots"][0]["releasable"] is False
    view = detonators.show_store(line_store, "EXP1", at=at(5, 11, month=10))
    assert view["expired_on_shelf"] == 0
    assert view["quarantined"] == 10
    # A second sweep finds nothing left to sweep.
    again = detonators.quarantine_expired(
        line_store, ACTOR, by_ref="KP01", at=at(5, 12, month=10)
    )
    assert again["swept"] == 0


def test_return_conditions_and_loss(line_store: Store) -> None:
    setup_book(line_store)
    issue_box(line_store)
    view = detonators.return_stock(
        line_store, ACTOR, "DETI0001", quantity=8, by_ref="KP01", at=at(3, 9)
    )
    assert view["outstanding"] == 12
    assert view["status"] == "partially_returned"
    assert view["quarantine"] is None
    # Damaged returns bypass the shelf into quarantine.
    view = detonators.return_stock(
        line_store,
        ACTOR,
        "DETI0001",
        quantity=3,
        by_ref="KP01",
        condition="damaged",
        at=at(3, 10),
    )
    assert view["quarantine"] == "DETQ0001"
    batch = detonators.show_batch(line_store, "DETB0002", at=at(3, 11))
    assert batch["in_store"] == 38
    assert batch["quarantined"] == 3
    assert batch["issued"] == 9
    # Cannot return more than is outstanding.
    with pytest.raises(ConflictError, match="can come back"):
        detonators.return_stock(
            line_store,
            ACTOR,
            "DETI0001",
            quantity=10,
            by_ref="KP01",
            at=at(3, 11),
        )
    # Loss raises an incident and keeps the ledger honest.
    view = detonators.report_lost(
        line_store,
        ACTOR,
        "DETI0001",
        quantity=1,
        by_ref="SG01",
        reason="tin tipped at the box steps",
        at=at(3, 12),
    )
    assert view["incident"] == "INC0001"
    assert view["outstanding"] == 8
    view = detonators.return_stock(
        line_store, ACTOR, "DETI0001", quantity=8, by_ref="KP01", at=at(4, 9)
    )
    assert view["status"] == "closed"
    assert view["outstanding"] == 0
    with pytest.raises(ConflictError, match="closed"):
        detonators.return_stock(
            line_store,
            ACTOR,
            "DETI0001",
            quantity=1,
            by_ref="KP01",
            at=at(4, 10),
        )
    batch = detonators.show_batch(line_store, "DETB0002", at=at(4, 10))
    assert batch["lost"] == 1
    assert batch["unaccounted"] == 0


def test_fog_placing_explosion_and_removal(line_store: Store) -> None:
    setup_book(line_store)
    issue_box(line_store)
    # Fog working answers to a fog observation, in a pair at least.
    with pytest.raises(ValidationError, match="fog observation"):
        detonators.place(
            line_store,
            ACTOR,
            issue_ref="DETI0001",
            quantity=2,
            placed_by_ref="SG01",
            purpose="fog_working",
            station_ref="ALP",
            at=at(3, 7),
        )
    code = fog_observation(line_store)
    with pytest.raises(ConflictError, match="at least 2"):
        detonators.place(
            line_store,
            ACTOR,
            issue_ref="DETI0001",
            quantity=1,
            placed_by_ref="SG01",
            purpose="fog_working",
            station_ref="ALP",
            weather_observation_ref=code,
            at=at(3, 7),
        )
    use = detonators.place(
        line_store,
        ACTOR,
        issue_ref="DETI0001",
        quantity=2,
        placed_by_ref="SG01",
        purpose="fog_working",
        station_ref="ALP",
        weather_observation_ref=code,
        at=at(3, 7),
    )
    assert use["code"] == "DETU0001"
    assert use["visibility_m"] == 120
    # What is on the rail cannot also be returned.
    with pytest.raises(ConflictError, match="on the rail"):
        detonators.return_stock(
            line_store,
            ACTOR,
            "DETI0001",
            quantity=19,
            by_ref="KP01",
            at=at(3, 8),
        )
    view = detonators.record_explosion(
        line_store, ACTOR, "DETU0001", by_ref="SG01", quantity=1, at=at(3, 8)
    )
    assert view["status"] == "partially_exploded"
    assert view["placed_remaining"] == 1
    view = detonators.remove_unused(
        line_store, ACTOR, "DETU0001", by_ref="SG01", at=at(3, 12)
    )
    assert view["status"] == "closed"
    assert view["removed_quantity"] == 1
    issue_view = detonators.show_issue(line_store, "DETI0001", at=at(3, 13))
    assert issue_view["outstanding"] == 19
    assert issue_view["placed_on_rail"] == 0
    batch = detonators.show_batch(line_store, "DETB0002", at=at(3, 13))
    assert batch["consumed"] == 1
    # Protection is three or it is not protection; mileposts must
    # lie on the section named.
    with pytest.raises(ConflictError, match="at least 3"):
        detonators.place(
            line_store,
            ACTOR,
            issue_ref="DETI0001",
            quantity=2,
            placed_by_ref="GD01",
            purpose="protection",
            section_ref="S1",
            milepost_m=3000,
            at=at(3, 14),
        )
    with pytest.raises(ConflictError, match="not on section"):
        detonators.place(
            line_store,
            ACTOR,
            issue_ref="DETI0001",
            quantity=3,
            placed_by_ref="GD01",
            purpose="protection",
            section_ref="S1",
            milepost_m=9000,
            at=at(3, 14),
        )
    use = detonators.place(
        line_store,
        ACTOR,
        issue_ref="DETI0001",
        quantity=3,
        placed_by_ref="GD01",
        purpose="protection",
        section_ref="S1",
        milepost_m=3000,
        at=at(3, 14),
    )
    view = detonators.record_explosion(
        line_store, ACTOR, use["code"], by_ref="GD01", at=at(3, 16)
    )
    assert view["status"] == "exploded"
    with pytest.raises(ConflictError, match="nothing is left"):
        detonators.record_explosion(
            line_store, ACTOR, use["code"], by_ref="GD01", at=at(3, 17)
        )


def test_fog_observation_must_warrant_working(line_store: Store) -> None:
    setup_book(line_store)
    issue_box(line_store)
    clear = weather.record_observation(
        line_store,
        ACTOR,
        condition="clear",
        observed_on=date(2024, 9, 3),
        observed_min=360,
        station="ALP",
    )
    with pytest.raises(ConflictError, match="not fog"):
        detonators.place(
            line_store,
            ACTOR,
            issue_ref="DETI0001",
            quantity=2,
            placed_by_ref="SG01",
            purpose="fog_working",
            station_ref="ALP",
            weather_observation_ref=clear["code"],
            at=at(3, 7),
        )
    thin = fog_observation(line_store, visibility=800)
    with pytest.raises(ConflictError, match="workable"):
        detonators.place(
            line_store,
            ACTOR,
            issue_ref="DETI0001",
            quantity=2,
            placed_by_ref="SG01",
            purpose="fog_working",
            station_ref="ALP",
            weather_observation_ref=thin,
            at=at(3, 7),
        )


def test_misfire_wait_recovery_and_disposal(line_store: Store) -> None:
    setup_book(line_store)
    issue_box(line_store)
    code = fog_observation(line_store)
    detonators.place(
        line_store,
        ACTOR,
        issue_ref="DETI0001",
        quantity=2,
        placed_by_ref="SG01",
        purpose="fog_working",
        station_ref="ALP",
        weather_observation_ref=code,
        at=at(3, 7),
    )
    detonators.record_explosion(
        line_store, ACTOR, "DETU0001", by_ref="SG01", quantity=1, at=at(3, 8)
    )
    view = detonators.record_misfire(
        line_store, ACTOR, "DETU0001", by_ref="SG01", at=at(3, 9)
    )
    assert view["status"] == "misfired"
    assert view["incident"] == "INC0001"
    assert view["misfire_safe_after"] == "2024-09-03T09:30"
    assert view["misfire_wait_remaining_minutes"] == 30
    # The half hour is absolute, whoever asks.
    with pytest.raises(ConflictError, match="nobody approaches"):
        detonators.recover_misfire(
            line_store, ACTOR, "DETU0001", by_ref="SG01", at=at(3, 9, 29)
        )
    view = detonators.recover_misfire(
        line_store, ACTOR, "DETU0001", by_ref="SG01", at=at(3, 9, 30)
    )
    assert view["status"] == "closed"
    assert view["quarantine"] == "DETQ0001"
    lots = detonators.list_quarantines(line_store, at=at(3, 10))
    assert lots[0]["reason"] == "misfire"
    assert lots[0]["releasable"] is False
    # A misfire never goes back on the shelf.
    with pytest.raises(ConflictError, match="only by disposal"):
        detonators.release_quarantine(
            line_store,
            ACTOR,
            "DETQ0001",
            by_ref="KP01",
            reason="looks fine",
            at=at(3, 11),
        )
    # Disposal: station master authorises, somebody else witnesses.
    with pytest.raises(ValidationError, match="other than the authoriser"):
        detonators.plan_disposal(
            line_store,
            ACTOR,
            quarantine_ref="DETQ0001",
            quantity=1,
            method="contractor_detonation",
            authorised_by_ref="SM01",
            witness_ref="SM01",
            planned_for=date(2024, 9, 10),
            at=at(4, 9),
        )
    with pytest.raises(ConflictError, match="station_master"):
        detonators.plan_disposal(
            line_store,
            ACTOR,
            quarantine_ref="DETQ0001",
            quantity=1,
            method="contractor_detonation",
            authorised_by_ref="SG01",
            witness_ref="GD01",
            planned_for=date(2024, 9, 10),
            at=at(4, 9),
        )
    disposal = detonators.plan_disposal(
        line_store,
        ACTOR,
        quarantine_ref="DETQ0001",
        quantity=1,
        method="contractor_detonation",
        authorised_by_ref="SM01",
        witness_ref="GD01",
        planned_for=date(2024, 9, 10),
        at=at(4, 9),
    )
    assert disposal["code"] == "DETD0001"
    # Not before its day, and only by its authoriser.
    with pytest.raises(ConflictError, match="not brought forward"):
        detonators.complete_disposal(
            line_store,
            ACTOR,
            "DETD0001",
            by_ref="SM01",
            certificate_ref="CERT-9",
            at=at(9, 9),
        )
    with pytest.raises(ConflictError, match="its authoriser"):
        detonators.complete_disposal(
            line_store,
            ACTOR,
            "DETD0001",
            by_ref="SM02",
            certificate_ref="CERT-9",
            at=at(10, 9),
        )
    view = detonators.complete_disposal(
        line_store,
        ACTOR,
        "DETD0001",
        by_ref="SM01",
        certificate_ref="CERT-9",
        at=at(10, 9),
    )
    assert view["status"] == "completed"
    lot = detonators.list_quarantines(line_store, at=at(10, 10))[0]
    assert lot["status"] == "disposed"
    assert lot["remaining"] == 0
    with pytest.raises(TransitionError):
        detonators.cancel_disposal(
            line_store, ACTOR, "DETD0001", reason="changed mind", at=at(11, 9)
        )
    batch = detonators.show_batch(line_store, "DETB0002", at=at(10, 10))
    assert batch["disposed"] == 1
    assert batch["consumed"] == 1
    assert batch["unaccounted"] == 0


def test_quarantine_release_and_transfer(line_store: Store) -> None:
    setup_book(line_store)
    detonators.add_store(
        line_store,
        ACTOR,
        code="EXP2",
        name="Bexhill explosives store",
        station_ref="BEX",
        location="Signal box cupboard",
        keeper_ref="SG01",
        min_stock=12,
        capacity=200,
        at=at(2, 9),
    )
    # Suspect stock is quarantined, examined and released with a reason.
    lot = detonators.quarantine_stock(
        line_store,
        ACTOR,
        batch_ref="DETB0002",
        store_ref="EXP1",
        quantity=5,
        reason="suspect",
        by_ref="KP01",
        notes="damp carton",
        at=at(2, 10),
    )
    assert lot["remaining"] == 5
    with pytest.raises(ConflictError, match="not expired"):
        detonators.quarantine_stock(
            line_store,
            ACTOR,
            batch_ref="DETB0002",
            store_ref="EXP1",
            quantity=1,
            reason="expired",
            by_ref="KP01",
            at=at(2, 10),
        )
    with pytest.raises(ValidationError, match="release reason"):
        detonators.release_quarantine(
            line_store, ACTOR, lot["code"], by_ref="KP01", at=at(3, 9)
        )
    view = detonators.release_quarantine(
        line_store,
        ACTOR,
        lot["code"],
        by_ref="KP01",
        quantity=2,
        reason="carton dry inside, seals intact",
        at=at(3, 9),
    )
    assert view["remaining"] == 3
    assert view["status"] == "partially_cleared"
    # Transfers are matched pairs; balances follow the ledger.
    result = detonators.transfer(
        line_store,
        ACTOR,
        batch_ref="DETB0002",
        from_store_ref="EXP1",
        to_store_ref="EXP2",
        quantity=20,
        by_ref="KP01",
        reason="stock the Bexhill box",
        at=at(3, 10),
    )
    assert result["from_store"]["on_shelf"] == 127
    assert result["to_store"]["on_shelf"] == 20
    assert result["to_store"]["low_stock"] is False
    batch = detonators.show_batch(line_store, "DETB0002", at=at(3, 11))
    assert batch["by_store"] == [
        {"store": "EXP1", "balance": 27},
        {"store": "EXP2", "balance": 20},
    ]
    with pytest.raises(ConflictError, match="cannot transfer"):
        detonators.transfer(
            line_store,
            ACTOR,
            batch_ref="DETB0002",
            from_store_ref="EXP2",
            to_store_ref="EXP1",
            quantity=21,
            by_ref="KP01",
            at=at(3, 11),
        )
    movements = detonators.list_movements(line_store, kind="transfer_out")
    assert len(movements) == 1
    assert movements[0]["other_store"] == "EXP2"
    assert movements[0]["store_delta"] == -20


def test_inspection_failure_blocks_issues(line_store: Store) -> None:
    setup_book(line_store)
    # The keeper does not inspect their own store.
    with pytest.raises(ConflictError, match="own store"):
        detonators.record_inspection(
            line_store,
            ACTOR,
            store_ref="EXP1",
            inspector_ref="KP01",
            security_ok=True,
            signage_ok=True,
            segregation_ok=True,
            dry_ok=True,
            at=at(5, 9),
        )
    view = detonators.record_inspection(
        line_store,
        ACTOR,
        store_ref="EXP1",
        inspector_ref="SM01",
        security_ok=True,
        signage_ok=False,
        segregation_ok=True,
        dry_ok=True,
        findings="explosives sign faded",
        at=at(5, 9),
    )
    assert view["result"] == "fail"
    assert "signage" in view["findings"]
    with pytest.raises(ConflictError, match="nothing issues"):
        issue_box(line_store, quantity=5, at=at(5, 10))
    compliance = detonators.compliance(line_store, "EXP1", at=at(5, 10))
    assert compliance["compliant"] is False
    assert compliance["issue_blockers"]
    # A fresh pass unblocks the store and sets the next due date.
    view = detonators.record_inspection(
        line_store,
        ACTOR,
        store_ref="EXP1",
        inspector_ref="SM01",
        security_ok=True,
        signage_ok=True,
        segregation_ok=True,
        dry_ok=True,
        at=at(6, 9),
    )
    assert view["result"] == "pass"
    store_view = detonators.show_store(line_store, "EXP1", at=at(6, 10))
    assert store_view["inspection_due_on"] == "2024-10-06"
    assert store_view["compliant"] is True
    assert issue_box(line_store, quantity=5, at=at(6, 11))["outstanding"] == 5
    # Thirty-one days on, the inspection is due again.
    due = detonators.due_list(line_store, at=at(7, 9, month=10))
    assert due["inspections_due"][0]["store"] == "EXP1"


def test_stocktake_discrepancy_freezes_and_resolves(
    line_store: Store,
) -> None:
    setup_book(line_store)
    # Every shelf batch must be counted, by two people, neither
    # of them the keeper counting alone.
    with pytest.raises(ValidationError, match="missing DETB0001"):
        detonators.record_stocktake(
            line_store,
            ACTOR,
            store_ref="EXP1",
            inspector_ref="SM01",
            second_checker_ref="GD01",
            counts={"DETB0002": 50},
            at=at(5, 9),
        )
    with pytest.raises(ValidationError, match="second checker"):
        detonators.record_stocktake(
            line_store,
            ACTOR,
            store_ref="EXP1",
            inspector_ref="SM01",
            second_checker_ref="SM01",
            counts={"DETB0001": 100, "DETB0002": 50},
            at=at(5, 9),
        )
    view = detonators.record_stocktake(
        line_store,
        ACTOR,
        store_ref="EXP1",
        inspector_ref="SM01",
        second_checker_ref="GD01",
        counts={"DETB0001": 98, "DETB0002": 50},
        at=at(5, 9),
    )
    assert view["result"] == "discrepancy"
    assert view["status"] == "open"
    assert view["discrepancy"] == -2
    assert view["lines"][0] == {
        "batch": "DETB0001",
        "expected_quantity": 100,
        "counted_quantity": 98,
        "discrepancy": -2,
    }
    # Frozen: no issues, no receipts, no second count.
    with pytest.raises(ConflictError, match="frozen"):
        issue_box(line_store, quantity=5, at=at(5, 10))
    with pytest.raises(ConflictError, match="unresolved"):
        detonators.record_stocktake(
            line_store,
            ACTOR,
            store_ref="EXP1",
            inspector_ref="SM02",
            second_checker_ref="GD01",
            counts={"DETB0001": 98, "DETB0002": 50},
            at=at(5, 10),
        )
    # The counter does not settle their own discrepancy.
    with pytest.raises(ConflictError, match="own discrepancy"):
        detonators.resolve_stocktake(
            line_store,
            ACTOR,
            view["code"],
            by_ref="SM01",
            resolution="written off",
            at=at(5, 11),
        )
    resolved = detonators.resolve_stocktake(
        line_store,
        ACTOR,
        view["code"],
        by_ref="SM02",
        resolution="two crushed under the cabinet hinge, written off",
        at=at(5, 11),
    )
    assert resolved["status"] == "resolved"
    batch = detonators.show_batch(line_store, "DETB0001", at=at(5, 12))
    assert batch["in_store"] == 98
    assert batch["unaccounted"] == 2
    movements = detonators.list_movements(line_store, kind="stocktake_adjustment")
    assert len(movements) == 1
    assert movements[0]["store_delta"] == -2
    assert movements[0]["inspection"] == view["code"]
    # Unfrozen again.
    assert issue_box(line_store, quantity=5, at=at(5, 13))["outstanding"] == 5
    # A clean count passes and closes at once.
    clean = detonators.record_stocktake(
        line_store,
        ACTOR,
        store_ref="EXP1",
        inspector_ref="SM01",
        second_checker_ref="GD01",
        counts={"DETB0001": 98, "DETB0002": 45},
        at=at(6, 9),
    )
    assert clean["result"] == "pass"
    assert clean["status"] == "closed"


def test_minimum_low_stock_and_store_closure(line_store: Store) -> None:
    setup_book(line_store)
    view = detonators.set_minimum(
        line_store, ACTOR, "EXP1", min_stock=200, by_ref="KP01", at=at(2, 9)
    )
    assert view["low_stock"] is True
    assert view["shortfall"] == 50
    low = detonators.low_stock(line_store, at=at(2, 10))
    assert low["count"] == 1
    assert low["low_stock"][0]["store"] == "EXP1"
    with pytest.raises(ConflictError, match="below the shelf"):
        detonators.set_minimum(
            line_store,
            ACTOR,
            "EXP1",
            min_stock=10,
            capacity=100,
            by_ref="KP01",
            at=at(2, 10),
        )
    detonators.set_minimum(
        line_store, ACTOR, "EXP1", min_stock=24, by_ref="KP01", at=at(2, 11)
    )
    # A store with stock cannot close.
    with pytest.raises(ConflictError, match="clear the book"):
        detonators.set_store_status(
            line_store,
            ACTOR,
            "EXP1",
            "closed",
            reason="refurbishment",
            at=at(3, 9),
        )
    detonators.add_store(
        line_store,
        ACTOR,
        code="EXP9",
        name="Cinderford store",
        station_ref="CIN",
        location="Cupboard",
        keeper_ref="KP01",
        min_stock=0,
        at=at(3, 9),
    )
    view = detonators.set_store_status(
        line_store,
        ACTOR,
        "EXP9",
        "closed",
        reason="never used",
        at=at(3, 10),
    )
    assert view["status"] == "closed"
    with pytest.raises(TransitionError):
        detonators.set_store_status(
            line_store,
            ACTOR,
            "EXP9",
            "closed",
            reason="again",
            at=at(3, 11),
        )
    view = detonators.set_store_status(line_store, ACTOR, "EXP9", "active", at=at(4, 9))
    assert view["status"] == "active"


def test_ledger_report_and_due(line_store: Store) -> None:
    setup_book(line_store)
    issue_box(line_store)
    code = fog_observation(line_store)
    detonators.place(
        line_store,
        ACTOR,
        issue_ref="DETI0001",
        quantity=2,
        placed_by_ref="SG01",
        purpose="fog_working",
        station_ref="ALP",
        weather_observation_ref=code,
        at=at(3, 7),
    )
    detonators.record_explosion(
        line_store, ACTOR, "DETU0001", by_ref="SG01", at=at(3, 8)
    )
    detonators.return_stock(
        line_store, ACTOR, "DETI0001", quantity=18, by_ref="KP01", at=at(3, 12)
    )
    report = detonators.report(line_store, at=at(4, 9))
    assert report["received"] == 150
    assert report["in_store"] == 148
    assert report["issued"] == 0
    assert report["consumed"] == 2
    assert report["accounted"] == 150
    assert report["unaccounted"] == 0
    assert report["open_issues"] == 0
    kinds = {row["kind"]: row for row in report["movements_by_kind"]}
    assert kinds["receipt"]["quantity"] == 150
    assert kinds["issue"]["quantity"] == 20
    assert kinds["exploded"]["quantity"] == 2
    assert kinds["return"]["quantity"] == 18
    movements = detonators.list_movements(
        line_store, batch_ref="DETB0002", on=date(2024, 9, 3)
    )
    assert [m["kind"] for m in movements] == ["exploded", "return"]
    # Every movement's deltas balance, receipts aside.
    for movement in detonators.list_movements(line_store):
        total = sum(
            movement[f"{bucket}_delta"]
            for bucket in (
                "store",
                "issued",
                "quarantine",
                "consumed",
                "disposed",
                "lost",
            )
        )
        if movement["kind"] == "receipt":
            assert total == movement["quantity"]
        else:
            assert total == 0
    due = detonators.due_list(line_store, at=at(4, 9))
    assert due["inspections_due"]  # never inspected yet
    assert due["misfires_pending"] == []
    assert due["overdue_issues"] == []


def test_competency_expiry_and_suspended_people(line_store: Store) -> None:
    setup_book(line_store)
    # Every competency in the setup ends 2025-06-01.  DETB0002
    # expires that day too, so DETB0001 is the FEFO batch on
    # 2 June -- and nobody competent is left to issue it.
    late = datetime(2025, 6, 2, 9, 0)
    with pytest.raises(ConflictError, match="no live"):
        detonators.issue(
            line_store,
            ACTOR,
            batch_ref="DETB0001",
            store_ref="EXP1",
            quantity=5,
            issued_by_ref="KP01",
            person_ref="GD01",
            at=late,
        )
    crew.set_person_status(line_store, ACTOR, "GD01", "suspended")
    with pytest.raises(ConflictError, match="suspended"):
        detonators.issue(
            line_store,
            ACTOR,
            batch_ref="DETB0002",
            store_ref="EXP1",
            quantity=5,
            issued_by_ref="KP01",
            person_ref="GD01",
            at=at(3, 9),
        )


def test_moment_parsing() -> None:
    assert detonators.parse_moment("2024-09-03T07:30") == datetime(2024, 9, 3, 7, 30)
    assert detonators.parse_moment("2024-09-03 07:30") == datetime(2024, 9, 3, 7, 30)
    for bad in ("2024-09-03", "2024-09-03T07:30:15", "tomorrow", ""):
        with pytest.raises(ValidationError):
            detonators.parse_moment(bad)
    assert detonators.format_moment(datetime(2024, 9, 3, 7, 30)) == ("2024-09-03T07:30")
    # The misfire wait is the rule-book half hour.
    assert detonators.MISFIRE_WAIT_MINUTES == 30
    assert detonators.MIN_PLACED["protection"] == 3
    assert timedelta(days=90) == timedelta(
        days=detonators.DEFAULT_DUE_BACK_DAYS["signal_box"]
    )
