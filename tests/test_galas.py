from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, galas, stock, visitors
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2026, 6, 1)
STARTS = date(2026, 9, 4)
ENDS = date(2026, 9, 6)
DAYS = (date(2026, 9, 4), date(2026, 9, 5), date(2026, 9, 6))


def setup_stock(store: Store) -> None:
    stock.add_locomotive(
        store,
        ACTOR,
        number="7820",
        name="Dinmore Manor",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=64_500,
        max_trailing_kg=180_000,
        max_speed_kmh=80,
        tractive_effort_deci_kn=900,
        boiler_cert_expires=date(2027, 3, 1),
        exam_due=date(2026, 12, 1),
        home_station="ALP",
    )
    stock.set_locomotive_status(store, ACTOR, "7820", "operational", on=ON)
    stock.add_locomotive(
        store,
        ACTOR,
        number="D7017",
        kind="diesel",
        wheel_arrangement="B",
        weight_kg=52_000,
        max_trailing_kg=120_000,
        max_speed_kmh=60,
        tractive_effort_deci_kn=700,
        exam_due=date(2026, 12, 1),
        home_station="ALP",
    )
    stock.set_locomotive_status(store, ACTOR, "D7017", "operational", on=ON)
    # A stored engine with papers in date: fit on paper, not in service.
    stock.add_locomotive(
        store,
        ACTOR,
        number="9999",
        kind="diesel",
        wheel_arrangement="B",
        weight_kg=40_000,
        max_trailing_kg=90_000,
        max_speed_kmh=50,
        tractive_effort_deci_kn=500,
        exam_due=date(2026, 12, 1),
    )


def setup_people(store: Store) -> None:
    for code, name, role in (
        ("DR01", "Dan Driver", "driver"),
        ("GD01", "Gail Guard", "guard"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2026, 1, 1),
            expires_on=date(2027, 6, 1),
        )
    crew.add_person(store, ACTOR, code="VL01", name="Val Volunteer")


def add_gala(store: Store, **kw: object) -> dict:
    args: dict = {
        "name": "Autumn Steam Gala",
        "theme": "Great Western",
        "starts_on": STARTS,
        "ends_on": ENDS,
        "on": ON,
    }
    args.update(kw)
    return galas.create_gala(store, ACTOR, **args)  # type: ignore[arg-type]


def roster_home(store: Store, gala: str = "GAL0001", **kw: object) -> dict:
    args: dict = {"loco_ref": "7820", "on": ON}
    args.update(kw)
    view = galas.roster_locomotive(store, ACTOR, gala, **args)  # type: ignore[arg-type]
    return view["locomotive"]


def plan(
    store: Store,
    roster_id: int,
    day: date,
    departs: int = 600,
    arrives: int = 640,
    **kw: object,
) -> dict:
    args: dict = {
        "roster_id": roster_id,
        "section_ref": "S1",
        "slot_on": day,
        "depart_min": departs,
        "arrive_min": arrives,
        "direction": "up",
        "on": ON,
    }
    args.update(kw)
    view = galas.plan_slot(store, ACTOR, "GAL0001", **args)  # type: ignore[arg-type]
    return view["slot"]


def staff(store: Store, gala: str = "GAL0001") -> None:
    for day in DAYS:
        galas.roster_shift(
            store,
            ACTOR,
            gala,
            person_ref="DR01",
            role="driver",
            shift_on=day,
            start_min=480,
            end_min=960,
            on=ON,
        )
        galas.roster_shift(
            store,
            ACTOR,
            gala,
            person_ref="GD01",
            role="guard",
            shift_on=day,
            start_min=480,
            end_min=960,
            on=ON,
        )


def ready_gala(store: Store, *, publish: bool = True) -> dict:
    """A gala with engine, daily slots, a product and crew: startable."""
    setup_stock(store)
    setup_people(store)
    add_gala(store)
    entry = roster_home(store, hire_fee_cents=90_000)
    for day in DAYS:
        plan(store, entry["roster_id"], day)
    galas.add_product(
        store,
        ACTOR,
        "GAL0001",
        name="Three-day rover",
        kind="multi_day",
        price_cents=6_000,
        concession_price_cents=4_500,
        capacity_per_day=200,
        on=ON,
    )
    staff(store)
    if publish:
        galas.publish(store, ACTOR, "GAL0001", on=ON)
    return entry


def test_create_rules(line_store: Store) -> None:
    view = add_gala(line_store)
    assert view["code"] == "GAL0001"
    assert view["status"] == "draft"
    assert view["gala_days"] == 3
    assert view["days_until_start"] == (STARTS - ON).days
    with pytest.raises(ConflictError, match="already runs"):
        add_gala(line_store)
    with pytest.raises(ValidationError, match="ends before it starts"):
        add_gala(
            line_store,
            name="Backwards",
            starts_on=ENDS,
            ends_on=STARTS,
        )
    with pytest.raises(ValidationError, match="at most 14 days"):
        add_gala(
            line_store,
            name="Marathon",
            starts_on=date(2026, 10, 1),
            ends_on=date(2026, 10, 20),
        )
    with pytest.raises(ValidationError, match="in the past"):
        add_gala(
            line_store,
            name="Yesterday",
            starts_on=date(2026, 5, 1),
            ends_on=date(2026, 5, 2),
        )
    with pytest.raises(ValidationError, match="actor"):
        galas.create_gala(
            line_store, None, name="No Actor", starts_on=STARTS, ends_on=ENDS, on=ON
        )


def test_roster_home_engine_rules(line_store: Store) -> None:
    setup_stock(line_store)
    add_gala(line_store)
    entry = roster_home(line_store, hire_fee_cents=90_000)
    assert entry["engine"] == "7820"
    assert entry["source"] == "home"
    assert entry["steaming_days"] == 3
    assert entry["fee_status"] == "unpaid"
    assert entry["fee_outstanding_cents"] == 90_000
    assert entry["problems"] == []
    # The same engine cannot be rostered twice to overlapping days.
    with pytest.raises(ConflictError, match="already rostered"):
        roster_home(line_store)
    # A second gala on the same dates cannot borrow it either.
    add_gala(
        line_store,
        name="Diesel Weekend",
        starts_on=date(2026, 9, 5),
        ends_on=date(2026, 9, 6),
    )
    with pytest.raises(ConflictError, match="already rostered to GAL0001"):
        galas.roster_locomotive(line_store, ACTOR, "GAL0002", loco_ref="7820", on=ON)
    # A stored engine is not fit to steam a gala.
    with pytest.raises(FitnessError, match="not operational"):
        roster_home(line_store, loco_ref="9999")
    # Steaming days must sit inside the gala.
    with pytest.raises(ValidationError, match="outside the gala"):
        roster_home(
            line_store,
            loco_ref="D7017",
            steaming_from=date(2026, 9, 3),
            steaming_to=ENDS,
        )
    # Exactly one engine source.
    with pytest.raises(ValidationError, match="exactly one engine"):
        galas.roster_locomotive(line_store, ACTOR, "GAL0001", on=ON)
    # A free home engine settles its nil fee at once.
    free = roster_home(line_store, loco_ref="D7017")
    assert free["hire_fee_cents"] == 0
    assert free["fee_status"] == "paid"
    assert free["fee_outstanding_cents"] == 0


def test_roster_visitor_engine(line_store: Store) -> None:
    setup_stock(line_store)
    add_gala(line_store)
    visitors.add_visit(
        line_store,
        ACTOR,
        owner_name="Northmoor Railway",
        loco_number="5555",
        kind="steam",
        weight_kg=58_000,
        axle_count=5,
        length_m=16,
        max_speed_kmh=70,
        boiler_cert_expires=date(2027, 1, 1),
        exam_due=date(2026, 12, 1),
        arrival_on=date(2026, 9, 3),
        departure_on=date(2026, 9, 7),
        transport_mode="low_loader",
        daily_hire_fee_cents=120_000,
        planned_running_days=3,
        on=ON,
    )
    # No insurance yet: the visitor cannot be promised to the gala.
    with pytest.raises(FitnessError, match="insurance does not span"):
        galas.roster_locomotive(
            line_store, ACTOR, "GAL0001", visitor_ref="VIS0001", on=ON
        )
    visitors.record_insurance(
        line_store,
        ACTOR,
        "VIS0001",
        insurer="Heritage Mutual",
        policy_ref="HM-5555",
        cover_value_cents=250_000_000,
        starts_on=date(2026, 9, 1),
        expires_on=date(2026, 9, 10),
        on=ON,
    )
    view = galas.roster_locomotive(
        line_store, ACTOR, "GAL0001", visitor_ref="VIS0001", on=ON
    )
    entry = view["locomotive"]
    assert entry["source"] == "visitor"
    assert entry["visit"] == "VIS0001"
    assert entry["engine"] == "5555"
    # The fee defaults to the visitor's daily rate over its steaming days.
    assert entry["hire_fee_cents"] == 360_000


def test_slot_conflicts_and_haulage(line_store: Store) -> None:
    setup_stock(line_store)
    add_gala(line_store)
    entry = roster_home(line_store)
    other = roster_home(line_store, loco_ref="D7017")
    slot = plan(
        line_store,
        entry["roster_id"],
        DAYS[0],
        origin_ref="ALP",
        platform=1,
        trailing_kg=150_000,
    )
    assert slot["code"] == "GSL0001"
    assert slot["departs"] == "10:00"
    # Single-line section: even the opposite direction may not overlap.
    with pytest.raises(ConflictError, match="single-line"):
        plan(
            line_store,
            other["roster_id"],
            DAYS[0],
            departs=620,
            arrives=660,
            direction="down",
        )
    # The same engine cannot run two slots at once, even elsewhere.
    with pytest.raises(ConflictError, match="already running slot"):
        plan(
            line_store,
            entry["roster_id"],
            DAYS[0],
            departs=620,
            arrives=660,
            section_ref="S2",
        )
    # The same platform cannot host two departures at once.
    with pytest.raises(ConflictError, match="platform 1 is occupied"):
        plan(
            line_store,
            other["roster_id"],
            DAYS[0],
            departs=620,
            arrives=660,
            section_ref="S2",
            origin_ref="ALP",
            platform=1,
        )
    # Back-to-back on the section is fine.
    plan(line_store, other["roster_id"], DAYS[0], departs=640, arrives=680)
    # Beyond the engine's trailing load is unfit, not a conflict.
    with pytest.raises(FitnessError, match="hauls at most"):
        plan(
            line_store,
            entry["roster_id"],
            DAYS[1],
            trailing_kg=200_000,
        )
    # Outside the gala dates is unusable input.
    with pytest.raises(ValidationError, match="a gala slot runs between"):
        plan(line_store, entry["roster_id"], date(2026, 9, 7))
    # Alport has two platforms; there is no platform 9.
    with pytest.raises(ValidationError, match="no platform 9"):
        plan(
            line_store,
            entry["roster_id"],
            DAYS[1],
            origin_ref="ALP",
            platform=9,
        )
    # Cancelling frees the section for a replacement slot.
    galas.cancel_slot(line_store, ACTOR, "GSL0001", on=ON)
    replacement = plan(line_store, other["roster_id"], DAYS[0])
    assert replacement["status"] == "planned"
    with pytest.raises(ConflictError, match="already cancelled"):
        galas.cancel_slot(line_store, ACTOR, "GSL0001", on=ON)


def test_slot_needs_steaming_day(line_store: Store) -> None:
    setup_stock(line_store)
    add_gala(line_store)
    entry = roster_home(line_store, steaming_from=DAYS[0], steaming_to=DAYS[1])
    plan(line_store, entry["roster_id"], DAYS[1])
    with pytest.raises(ConflictError, match="not available"):
        plan(line_store, entry["roster_id"], DAYS[2])


def test_publish_and_start_gates(line_store: Store) -> None:
    setup_stock(line_store)
    setup_people(line_store)
    add_gala(line_store)
    with pytest.raises(ConflictError, match="no locomotive rostered"):
        galas.publish(line_store, ACTOR, "GAL0001", on=ON)
    entry = roster_home(line_store)
    with pytest.raises(ConflictError, match="no gala service planned"):
        galas.publish(line_store, ACTOR, "GAL0001", on=ON)
    plan(line_store, entry["roster_id"], DAYS[0])
    view = galas.publish(line_store, ACTOR, "GAL0001", on=ON)
    assert view["status"] == "published"
    with pytest.raises(TransitionError, match="already published"):
        galas.publish(line_store, ACTOR, "GAL0001", on=ON)
    # Published is not ready: two days have no service, no product,
    # and no crew.  Starting names the blockers.
    readiness = galas.readiness(line_store, "GAL0001", on=ON)
    assert readiness["ready"] is False
    assert any("no ticket product" in b for b in readiness["blockers"])
    blockers = readiness["blockers"]
    assert any("no gala service planned on 2026-09-05" in b for b in blockers)
    assert any("no driver shift" in b for b in readiness["blockers"])
    with pytest.raises(ConflictError, match="not ready to start"):
        galas.start(line_store, ACTOR, "GAL0001", on=STARTS)
    with pytest.raises(ConflictError, match="cannot start"):
        galas.start(line_store, ACTOR, "GAL0001", on=date(2026, 9, 3))


def test_ready_gala_starts(line_store: Store) -> None:
    ready_gala(line_store)
    readiness = galas.readiness(line_store, "GAL0001", on=ON)
    assert readiness["ready"] is True
    assert readiness["blockers"] == []
    view = galas.start(line_store, ACTOR, "GAL0001", on=STARTS)
    assert view["status"] == "running"
    # Planning is over once the gates open.
    with pytest.raises(ConflictError, match="draft or published"):
        galas.add_product(
            line_store,
            ACTOR,
            "GAL0001",
            name="Late rover",
            kind="one_day",
            price_cents=1000,
            capacity_per_day=10,
            on=STARTS,
        )


def test_product_rules(line_store: Store) -> None:
    add_gala(line_store)
    rover = galas.add_product(
        line_store,
        ACTOR,
        "GAL0001",
        name="Three-day rover",
        kind="multi_day",
        price_cents=6_000,
        concession_price_cents=4_500,
        capacity_per_day=200,
        on=ON,
    )["product"]
    assert rover["code"] == "GPR0001"
    assert rover["validity_days"] == 3
    assert rover["admissions_per_ticket"] == 1
    family = galas.add_product(
        line_store,
        ACTOR,
        "GAL0001",
        name="Family rover",
        kind="family",
        price_cents=9_000,
        capacity_per_day=40,
        on=ON,
    )["product"]
    assert family["admissions_per_ticket"] == 4
    with pytest.raises(ValidationError, match="already the concession"):
        galas.add_product(
            line_store,
            ACTOR,
            "GAL0001",
            name="Family concession",
            kind="family",
            price_cents=9_000,
            concession_price_cents=7_000,
            capacity_per_day=40,
            on=ON,
        )
    with pytest.raises(ValidationError, match="below the full price"):
        galas.add_product(
            line_store,
            ACTOR,
            "GAL0001",
            name="Dear concession",
            kind="one_day",
            price_cents=3_000,
            concession_price_cents=3_000,
            capacity_per_day=40,
            on=ON,
        )
    with pytest.raises(ValidationError, match="exceeds the 3-day gala"):
        galas.add_product(
            line_store,
            ACTOR,
            "GAL0001",
            name="Week rover",
            kind="multi_day",
            price_cents=9_000,
            capacity_per_day=40,
            validity_days=7,
            on=ON,
        )
    with pytest.raises(ConflictError, match="already sells"):
        galas.add_product(
            line_store,
            ACTOR,
            "GAL0001",
            name="three-day rover",
            kind="multi_day",
            price_cents=6_000,
            capacity_per_day=10,
            on=ON,
        )


def test_sales_capacity_concession_and_check_in(line_store: Store) -> None:
    ready_gala(line_store)
    family = galas.add_product(
        line_store,
        ACTOR,
        "GAL0001",
        name="Family rover",
        kind="family",
        price_cents=9_000,
        capacity_per_day=8,
        on=ON,
    )["product"]
    # Tickets sell only once published -- this gala is, so they sell.
    sale = galas.sell_tickets(
        line_store, ACTOR, "GPR0001", buyer_name="Ada Lovelace", quantity=2, on=ON
    )["sale"]
    assert sale["code"] == "GSA0001"
    assert sale["total_cents"] == 12_000
    assert sale["valid_from"] == "2026-09-04"
    assert sale["valid_to"] == "2026-09-06"
    concession = galas.sell_tickets(
        line_store,
        ACTOR,
        "GPR0001",
        buyer_name="Old Timer",
        concession=True,
        on=ON,
    )["sale"]
    assert concession["unit_price_cents"] == 4_500
    # A family ticket takes four admissions: two fill the day.
    galas.sell_tickets(
        line_store, ACTOR, family["code"], buyer_name="The Smiths", quantity=2, on=ON
    )
    with pytest.raises(ConflictError, match="sold out"):
        galas.sell_tickets(
            line_store, ACTOR, family["code"], buyer_name="Too Late", on=ON
        )
    # No concession where none is offered.
    with pytest.raises(ValidationError, match="no concession price"):
        galas.sell_tickets(
            line_store,
            ACTOR,
            family["code"],
            buyer_name="Hopeful",
            concession=True,
            valid_from=DAYS[1],
            on=ON,
        )
    # Validity must fit inside the gala.
    with pytest.raises(ValidationError, match="outside the gala"):
        galas.sell_tickets(
            line_store,
            ACTOR,
            "GPR0001",
            buyer_name="Early Bird",
            valid_from=date(2026, 9, 3),
            on=ON,
        )
    # Check-in issues the wristband once, inside validity.
    with pytest.raises(ConflictError, match="is valid"):
        galas.check_in(line_store, ACTOR, "GSA0001", on=date(2026, 9, 3))
    checked = galas.check_in(line_store, ACTOR, "GSA0001", on=STARTS)["sale"]
    assert checked["status"] == "checked_in"
    assert checked["wristband_code"] == "WB-GSA0001"
    with pytest.raises(ConflictError, match="was checked in"):
        galas.check_in(line_store, ACTOR, "GSA0001", on=STARTS)
    with pytest.raises(ConflictError, match="not refunded"):
        galas.refund_sale(line_store, ACTOR, "GSA0001", on=ON)


def test_sales_need_published_gala(line_store: Store) -> None:
    ready_gala(line_store, publish=False)
    with pytest.raises(ConflictError, match="tickets sell once"):
        galas.sell_tickets(line_store, ACTOR, "GPR0001", buyer_name="Too Soon", on=ON)


def test_refund_tiers(line_store: Store) -> None:
    ready_gala(line_store)
    assert galas.refund_percent(28) == 100
    assert galas.refund_percent(27) == 75
    assert galas.refund_percent(14) == 75
    assert galas.refund_percent(13) == 50
    assert galas.refund_percent(7) == 50
    assert galas.refund_percent(6) == 25
    assert galas.refund_percent(2) == 25
    assert galas.refund_percent(1) == 0
    sale = galas.sell_tickets(
        line_store, ACTOR, "GPR0001", buyer_name="Ada", quantity=2, on=ON
    )["sale"]
    # Twenty days out earns three quarters back.
    view = galas.refund_sale(line_store, ACTOR, sale["code"], on=date(2026, 8, 15))
    assert view["sale"]["refund_percent"] == 75
    assert view["sale"]["refunded_cents"] == 9_000
    assert view["sale"]["status"] == "refunded"
    with pytest.raises(ConflictError, match="already refunded"):
        galas.refund_sale(line_store, ACTOR, sale["code"], on=ON)
    late = galas.sell_tickets(line_store, ACTOR, "GPR0001", buyer_name="Late", on=ON)[
        "sale"
    ]
    with pytest.raises(ConflictError, match="earns no refund"):
        galas.refund_sale(line_store, ACTOR, late["code"], on=date(2026, 9, 3))


def test_shift_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_gala(line_store)
    shift = galas.roster_shift(
        line_store,
        ACTOR,
        "GAL0001",
        person_ref="DR01",
        role="driver",
        shift_on=DAYS[0],
        start_min=480,
        end_min=960,
        station_ref="ALP",
        on=ON,
    )["shift"]
    assert shift["minutes"] == 480
    assert shift["station"] == "ALP"
    # Overlap, then insufficient rest the next morning.
    with pytest.raises(ConflictError, match="already works"):
        galas.roster_shift(
            line_store,
            ACTOR,
            "GAL0001",
            person_ref="DR01",
            role="steward",
            shift_on=DAYS[0],
            start_min=900,
            end_min=1020,
            on=ON,
        )
    with pytest.raises(ConflictError, match="hours' rest"):
        galas.roster_shift(
            line_store,
            ACTOR,
            "GAL0001",
            person_ref="DR01",
            role="driver",
            shift_on=DAYS[1],
            start_min=180,
            end_min=660,
            on=ON,
        )
    # A safety role needs the competency; a steward does not.
    with pytest.raises(ConflictError, match="holds no guard competency"):
        galas.roster_shift(
            line_store,
            ACTOR,
            "GAL0001",
            person_ref="VL01",
            role="guard",
            shift_on=DAYS[0],
            start_min=480,
            end_min=960,
            on=ON,
        )
    galas.roster_shift(
        line_store,
        ACTOR,
        "GAL0001",
        person_ref="VL01",
        role="steward",
        shift_on=DAYS[0],
        start_min=480,
        end_min=960,
        on=ON,
    )
    # Over twelve hours is unusable input, outside dates likewise.
    with pytest.raises(ValidationError, match="at most 12 hours"):
        galas.roster_shift(
            line_store,
            ACTOR,
            "GAL0001",
            person_ref="VL01",
            role="steward",
            shift_on=DAYS[1],
            start_min=360,
            end_min=1140,
            on=ON,
        )
    with pytest.raises(ValidationError, match="a gala shift falls between"):
        galas.roster_shift(
            line_store,
            ACTOR,
            "GAL0001",
            person_ref="VL01",
            role="steward",
            shift_on=date(2026, 9, 7),
            start_min=480,
            end_min=960,
            on=ON,
        )
    # Cancelling frees the person for a replacement shift.
    galas.cancel_shift(line_store, ACTOR, "GAL0001", shift["shift_id"], on=ON)
    galas.roster_shift(
        line_store,
        ACTOR,
        "GAL0001",
        person_ref="DR01",
        role="driver",
        shift_on=DAYS[0],
        start_min=480,
        end_min=960,
        on=ON,
    )


def test_shift_weekly_cap(line_store: Store) -> None:
    crew.add_person(
        line_store, ACTOR, code="PT01", name="Part Timer", max_weekly_hours=10
    )
    add_gala(line_store)
    galas.roster_shift(
        line_store,
        ACTOR,
        "GAL0001",
        person_ref="PT01",
        role="catering",
        shift_on=DAYS[0],
        start_min=480,
        end_min=960,
        on=ON,
    )
    with pytest.raises(ConflictError, match="weekly cap"):
        galas.roster_shift(
            line_store,
            ACTOR,
            "GAL0001",
            person_ref="PT01",
            role="catering",
            shift_on=DAYS[1],
            start_min=480,
            end_min=960,
            on=ON,
        )


def test_withdraw_locomotive(line_store: Store) -> None:
    setup_stock(line_store)
    add_gala(line_store)
    entry = roster_home(line_store, hire_fee_cents=50_000)
    plan(line_store, entry["roster_id"], DAYS[0])
    with pytest.raises(ConflictError, match="still has planned slots"):
        galas.withdraw_locomotive(
            line_store,
            ACTOR,
            "GAL0001",
            entry["roster_id"],
            reason="Failed exam",
            on=ON,
        )
    galas.cancel_slot(line_store, ACTOR, "GSL0001", on=ON)
    view = galas.withdraw_locomotive(
        line_store, ACTOR, "GAL0001", entry["roster_id"], reason="Failed exam", on=ON
    )
    assert view["locomotive"]["status"] == "withdrawn"
    assert view["locomotive"]["fee_status"] == "waived"
    assert view["hire_fees_outstanding_cents"] == 0
    # Withdrawn, the engine may be rostered afresh.
    again = roster_home(line_store)
    assert again["status"] == "rostered"


def test_settlement_and_close_gate(line_store: Store) -> None:
    entry = ready_gala(line_store)
    galas.sell_tickets(
        line_store, ACTOR, "GPR0001", buyer_name="Ada", quantity=10, on=ON
    )
    refunded = galas.sell_tickets(
        line_store, ACTOR, "GPR0001", buyer_name="Bob", quantity=2, on=ON
    )["sale"]
    galas.refund_sale(line_store, ACTOR, refunded["code"], on=ON)
    galas.start(line_store, ACTOR, "GAL0001", on=STARTS)
    # The gala cannot close before it ends, nor unsettled after.
    with pytest.raises(ConflictError, match="closes after"):
        galas.close(line_store, ACTOR, "GAL0001", on=ENDS)
    with pytest.raises(ConflictError, match="cannot close unsettled"):
        galas.close(line_store, ACTOR, "GAL0001", on=date(2026, 9, 7))
    settlement = galas.settlement(line_store, "GAL0001", on=ENDS)
    assert settlement["gross_revenue_cents"] == 72_000
    assert settlement["refunds_cents"] == 12_000
    assert settlement["net_revenue_cents"] == 60_000
    assert settlement["hire_fees_owed_cents"] == 90_000
    assert settlement["hire_fees_outstanding_cents"] == 90_000
    assert settlement["net_position_cents"] == -30_000
    assert settlement["settled"] is False
    assert settlement["by_product"][0]["tickets_sold"] == 12
    # Instalments, never beyond the fee.
    with pytest.raises(ConflictError, match="overpays"):
        galas.pay_hire_fee(
            line_store,
            ACTOR,
            "GAL0001",
            entry["roster_id"],
            amount_cents=90_001,
            on=ENDS,
        )
    galas.pay_hire_fee(
        line_store,
        ACTOR,
        "GAL0001",
        entry["roster_id"],
        amount_cents=40_000,
        on=ENDS,
    )
    paid = galas.pay_hire_fee(
        line_store,
        ACTOR,
        "GAL0001",
        entry["roster_id"],
        amount_cents=50_000,
        on=date(2026, 9, 7),
    )
    assert paid["locomotive"]["fee_status"] == "paid"
    with pytest.raises(ConflictError, match="nothing is owed"):
        galas.pay_hire_fee(
            line_store,
            ACTOR,
            "GAL0001",
            entry["roster_id"],
            amount_cents=1,
            on=date(2026, 9, 7),
        )
    closed = galas.close(line_store, ACTOR, "GAL0001", on=date(2026, 9, 7))
    assert closed["status"] == "closed"
    assert closed["settlement"]["settled"] is True
    assert closed["settlement"]["cash_position_cents"] == -30_000


def test_waive_fee_lets_gala_close(line_store: Store) -> None:
    entry = ready_gala(line_store)
    galas.start(line_store, ACTOR, "GAL0001", on=STARTS)
    view = galas.waive_hire_fee(
        line_store,
        ACTOR,
        "GAL0001",
        entry["roster_id"],
        reason="Owner donated the weekend",
        on=ENDS,
    )
    assert view["locomotive"]["fee_status"] == "waived"
    assert view["hire_fees_outstanding_cents"] == 0
    closed = galas.close(line_store, ACTOR, "GAL0001", on=date(2026, 9, 7))
    assert closed["settlement"]["hire_fees_waived_cents"] == 90_000
    assert closed["settlement"]["hire_fees_owed_cents"] == 0


def test_cancel_refunds_everyone(line_store: Store) -> None:
    ready_gala(line_store)
    galas.sell_tickets(
        line_store, ACTOR, "GPR0001", buyer_name="Ada", quantity=3, on=ON
    )
    view = galas.cancel(
        line_store, ACTOR, "GAL0001", reason="Flooded cutting", on=date(2026, 8, 20)
    )
    assert view["status"] == "cancelled"
    assert view["refunded_cents"] == 18_000
    show = galas.show_gala(line_store, "GAL0001", on=ON)
    assert show["sales"][0]["status"] == "refunded"
    assert show["sales"][0]["refund_percent"] == 100
    assert all(s["status"] == "cancelled" for s in show["slots"])
    assert all(s["status"] == "cancelled" for s in show["shifts"])
    assert show["settlement"]["settled"] is True
    assert show["settlement"]["net_revenue_cents"] == 0
    # A running gala cannot be cancelled, only closed.
    ready = galas.list_galas(line_store, status="cancelled", on=ON)
    assert [g["code"] for g in ready] == ["GAL0001"]
    with pytest.raises(TransitionError, match="already cancelled"):
        galas.cancel(line_store, ACTOR, "GAL0001", reason="Again", on=ON)


def test_list_show_due_and_report(line_store: Store) -> None:
    ready_gala(line_store)
    galas.sell_tickets(
        line_store, ACTOR, "GPR0001", buyer_name="Ada", quantity=5, on=ON
    )
    add_gala(
        line_store,
        name="Winter Diesel Gala",
        theme="Diesel",
        starts_on=date(2026, 11, 13),
        ends_on=date(2026, 11, 15),
    )
    assert [g["code"] for g in galas.list_galas(line_store, on=ON)] == [
        "GAL0001",
        "GAL0002",
    ]
    assert [g["code"] for g in galas.list_galas(line_store, theme="diesel", on=ON)] == [
        "GAL0002"
    ]
    show = galas.show_gala(line_store, "GAL0001", on=ON)
    assert show["tickets_sold"] == 5
    assert len(show["slots"]) == 3
    assert len(show["shifts"]) == 6
    assert show["readiness"]["ready"] is True
    due = galas.due_list(line_store, on=date(2026, 8, 20))
    assert due["starting_within_week"] == []
    assert due["fees_outstanding"] == [{"code": "GAL0001", "outstanding_cents": 90_000}]
    report = galas.report(line_store, on=ON)
    assert report["galas"] == 2
    assert report["by_status"] == {"published": 1, "draft": 1}
    assert report["net_revenue_cents"] == 30_000
    assert report["next_gala"] == "GAL0001"
