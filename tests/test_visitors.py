from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, visitors
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)
ARRIVAL = date(2024, 9, 4)
DEPARTURE = date(2024, 9, 13)


def setup_people(store: Store) -> None:
    people = (
        ("FT01", "Fay Fitter", "fitter", date(2025, 6, 1)),
        ("SE01", "Sue Examiner", "structures_examiner", date(2025, 6, 1)),
        ("DR01", "Dan Driver", "driver", date(2024, 9, 20)),
        ("FM01", "Flo Fireman", "fireman", date(2024, 9, 10)),
    )
    for code, name, role, expires in people:
        crew.add_person(store, ACTOR, code=code, name=name)
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2024, 1, 1),
            expires_on=expires,
        )
    crew.add_person(store, ACTOR, code="XX01", name="Xan Nobody")


def add_visit(store: Store, **kw: object) -> dict:
    args: dict = {
        "owner_name": "Northmoor Railway",
        "loco_number": "7820",
        "loco_name": "Dinmore Manor",
        "loco_class": "Manor",
        "kind": "steam",
        "wheel_arrangement": "4-6-0",
        "weight_kg": 64_500,
        "axle_count": 5,
        "length_m": 17,
        "max_speed_kmh": 80,
        "boiler_cert_expires": date(2025, 3, 1),
        "exam_due": date(2024, 12, 1),
        "arrival_on": ARRIVAL,
        "departure_on": DEPARTURE,
        "transport_mode": "low_loader",
        "daily_hire_fee_cents": 120_000,
        "planned_running_days": 6,
        "min_running_days": 4,
        "on": ON,
    }
    args.update(kw)
    return visitors.add_visit(store, ACTOR, **args)  # type: ignore[arg-type]


def insure(store: Store, visit: str = "VIS0001", **kw: object) -> dict:
    args: dict = {
        "insurer": "Heritage Mutual",
        "policy_ref": "HM-7820",
        "cover_value_cents": 250_000_000,
        "starts_on": date(2024, 9, 1),
        "expires_on": DEPARTURE,
        "on": ON,
    }
    args.update(kw)
    return visitors.record_insurance(store, ACTOR, visit, **args)  # type: ignore[arg-type]


def arrive_on_site(store: Store, visit: str = "VIS0001") -> dict:
    insure(store, visit)
    visitors.record_payment(store, ACTOR, visit, amount_cents=180_000, on=ON)
    visitors.book_movement(
        store,
        ACTOR,
        visit,
        direction="inbound",
        mode="low_loader",
        movement_on=date(2024, 9, 3),
        carrier="Heavy Haul Ltd",
        capacity_kg=80_000,
        cost_cents=250_000,
        on=ON,
    )
    return visitors.arrive(store, ACTOR, visit, on=ARRIVAL)


def prepare(store: Store, visit: str = "VIS0001", axle_limit_kg: int = 13_000) -> None:
    visitors.assess_section(
        store,
        ACTOR,
        visit,
        section_ref="S1",
        section_axle_limit_kg=axle_limit_kg,
        gauging="passed",
        assessed_by_ref="SE01",
        assessed_on=ARRIVAL,
        on=ARRIVAL,
    )
    visitors.record_gauging(
        store,
        ACTOR,
        visit,
        result="passed",
        checked_by_ref="FT01",
        gauged_on=ARRIVAL,
        on=ARRIVAL,
    )
    visitors.assign_pilot(
        store, ACTOR, visit, pilot_ref="DR01", role="driver", on=ARRIVAL
    )


def test_agreement_rules(line_store: Store) -> None:
    view = add_visit(line_store)
    assert view["code"] == "VIS0001"
    assert view["axle_load_kg"] == 12_900
    assert view["visit_days"] == 10
    # Deposit defaults to a quarter of the planned hire: 6 x $1,200 / 4.
    assert view["invoice"]["deposit_cents"] == 180_000
    assert view["invoice"]["estimated_hire_cents"] == 720_000
    # The same engine cannot be promised to two overlapping visits.
    with pytest.raises(ConflictError, match="already promised"):
        add_visit(line_store)
    with pytest.raises(ValidationError, match="boiler certificate expiry"):
        add_visit(line_store, loco_number="9999", boiler_cert_expires=None)
    with pytest.raises(ValidationError, match="no boiler certificate"):
        add_visit(line_store, loco_number="D123", kind="diesel")
    with pytest.raises(FitnessError, match="before arrival"):
        add_visit(
            line_store,
            loco_number="5555",
            boiler_cert_expires=date(2024, 9, 1),
        )
    with pytest.raises(ValidationError, match="planned running days"):
        add_visit(line_store, loco_number="4444", planned_running_days=11)
    with pytest.raises(ValidationError, match="in the past"):
        add_visit(
            line_store,
            loco_number="3333",
            arrival_on=date(2024, 5, 1),
            departure_on=date(2024, 5, 5),
            planned_running_days=2,
        )
    with pytest.raises(ValidationError, match="actor"):
        visitors.add_visit(
            line_store,
            None,
            owner_name="X",
            loco_number="1",
            kind="diesel",
            weight_kg=10_000,
            axle_count=2,
            length_m=8,
            max_speed_kmh=40,
            exam_due=date(2025, 1, 1),
            arrival_on=ARRIVAL,
            departure_on=DEPARTURE,
            transport_mode="rail_freight",
            daily_hire_fee_cents=1000,
            planned_running_days=1,
            on=ON,
        )


def test_insurance_movement_and_arrival_gates(line_store: Store) -> None:
    setup_people(line_store)
    add_visit(line_store)
    with pytest.raises(ConflictError, match="no insurance recorded"):
        visitors.arrive(line_store, ACTOR, "VIS0001", on=ARRIVAL)
    with pytest.raises(ValidationError, match="below the"):
        insure(line_store, cover_value_cents=100_000)
    # Cover ending the day before departure does not span the visit.
    with pytest.raises(ConflictError, match="must span the visit"):
        insure(line_store, expires_on=date(2024, 9, 12))
    insure(line_store)
    with pytest.raises(ValidationError, match="names its carrier"):
        visitors.book_movement(
            line_store,
            ACTOR,
            "VIS0001",
            direction="inbound",
            mode="low_loader",
            movement_on=date(2024, 9, 3),
            capacity_kg=80_000,
            on=ON,
        )
    with pytest.raises(FitnessError, match="the loader carries"):
        visitors.book_movement(
            line_store,
            ACTOR,
            "VIS0001",
            direction="inbound",
            mode="low_loader",
            movement_on=date(2024, 9, 3),
            carrier="Heavy Haul Ltd",
            capacity_kg=60_000,
            on=ON,
        )
    with pytest.raises(ValidationError, match="week up to arrival"):
        visitors.book_movement(
            line_store,
            ACTOR,
            "VIS0001",
            direction="inbound",
            mode="low_loader",
            movement_on=date(2024, 8, 20),
            carrier="Heavy Haul Ltd",
            capacity_kg=80_000,
            on=ON,
        )
    visitors.book_movement(
        line_store,
        ACTOR,
        "VIS0001",
        direction="inbound",
        mode="low_loader",
        movement_on=date(2024, 9, 3),
        carrier="Heavy Haul Ltd",
        capacity_kg=80_000,
        cost_cents=250_000,
        on=ON,
    )
    with pytest.raises(ConflictError, match="already has a inbound"):
        visitors.book_movement(
            line_store,
            ACTOR,
            "VIS0001",
            direction="inbound",
            mode="low_loader",
            movement_on=ARRIVAL,
            carrier="Heavy Haul Ltd",
            capacity_kg=80_000,
            on=ON,
        )
    # Deposit still outstanding: the engine does not arrive.
    with pytest.raises(ConflictError, match="deposit"):
        visitors.arrive(line_store, ACTOR, "VIS0001", on=ARRIVAL)
    visitors.record_payment(line_store, ACTOR, "VIS0001", amount_cents=100_000, on=ON)
    view = visitors.record_payment(
        line_store, ACTOR, "VIS0001", amount_cents=80_000, on=ON
    )
    assert view["invoice"]["paid_cents"] == 180_000
    view = visitors.arrive(line_store, ACTOR, "VIS0001", on=ARRIVAL)
    assert view["status"] == "on_site" and view["arrived_on"] == "2024-09-04"
    show = visitors.show_visit(line_store, "VIS0001", on=ARRIVAL)
    assert show["movements"][0]["status"] == "completed"
    assert len(show["payments"]) == 2


def test_route_availability(line_store: Store) -> None:
    setup_people(line_store)
    add_visit(line_store)
    arrive_on_site(line_store)
    with pytest.raises(ConflictError, match="neither structures_examiner"):
        visitors.assess_section(
            line_store,
            ACTOR,
            "VIS0001",
            section_ref="S1",
            section_axle_limit_kg=13_000,
            gauging="passed",
            assessed_by_ref="XX01",
            assessed_on=ARRIVAL,
            on=ARRIVAL,
        )
    view = visitors.assess_section(
        line_store,
        ACTOR,
        "VIS0001",
        section_ref="S1",
        section_axle_limit_kg=13_000,
        gauging="passed",
        assessed_by_ref="SE01",
        assessed_on=ARRIVAL,
        on=ARRIVAL,
    )
    # S1 allows 40 km/h; the engine could do 80, the section governs.
    assert view["clearance"]["permitted"] is True
    assert view["clearance"]["permitted_speed_kmh"] == 40
    # S2 assessed at 12t per axle: the 12.9t axle load is over it.
    view = visitors.assess_section(
        line_store,
        ACTOR,
        "VIS0001",
        section_ref="S2",
        section_axle_limit_kg=12_000,
        gauging="passed",
        assessed_by_ref="FT01",
        assessed_on=ARRIVAL,
        on=ARRIVAL,
    )
    assert view["clearance"]["permitted"] is False
    assert "over the section limit" in view["clearance"]["refusal_reasons"][0]
    assert view["permitted_sections"] == ["S1"]
    with pytest.raises(ValidationError, match="carries a speed cap"):
        visitors.assess_section(
            line_store,
            ACTOR,
            "VIS0001",
            section_ref="S2",
            section_axle_limit_kg=14_000,
            gauging="restricted",
            assessed_by_ref="SE01",
            assessed_on=ARRIVAL,
            on=ARRIVAL,
        )
    with pytest.raises(ValidationError, match="below the section limit"):
        visitors.assess_section(
            line_store,
            ACTOR,
            "VIS0001",
            section_ref="S2",
            section_axle_limit_kg=14_000,
            gauging="restricted",
            speed_cap_kmh=25,
            assessed_by_ref="SE01",
            assessed_on=ARRIVAL,
            on=ARRIVAL,
        )
    # Re-assessment replaces the verdict: restricted at 15 km/h.
    view = visitors.assess_section(
        line_store,
        ACTOR,
        "VIS0001",
        section_ref="S2",
        section_axle_limit_kg=14_000,
        gauging="restricted",
        speed_cap_kmh=15,
        assessed_by_ref="SE01",
        assessed_on=ARRIVAL,
        on=ARRIVAL,
    )
    assert view["clearance"]["permitted_speed_kmh"] == 15
    assert view["permitted_sections"] == ["S1", "S2"]


def test_running_days_and_pilot(line_store: Store) -> None:
    setup_people(line_store)
    add_visit(line_store)
    arrive_on_site(line_store)
    # Nothing prepared: gauging is the first gate.
    with pytest.raises(ConflictError, match="gauging"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 5)
        )
    visitors.record_gauging(
        line_store,
        ACTOR,
        "VIS0001",
        result="failed",
        checked_by_ref="FT01",
        gauged_on=ARRIVAL,
        on=ARRIVAL,
    )
    with pytest.raises(ConflictError, match="gauging"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 5)
        )
    visitors.record_gauging(
        line_store,
        ACTOR,
        "VIS0001",
        result="passed",
        checked_by_ref="FT01",
        gauged_on=ARRIVAL,
        on=ARRIVAL,
    )
    with pytest.raises(ConflictError, match="cleared for no section"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 5)
        )
    visitors.assess_section(
        line_store,
        ACTOR,
        "VIS0001",
        section_ref="S1",
        section_axle_limit_kg=13_000,
        gauging="passed",
        assessed_by_ref="SE01",
        assessed_on=ARRIVAL,
        on=ARRIVAL,
    )
    with pytest.raises(ConflictError, match="home pilot"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 5)
        )
    # FM01's fireman ticket ends before departure; she cannot pilot.
    with pytest.raises(ConflictError, match="expired"):
        visitors.assign_pilot(
            line_store,
            ACTOR,
            "VIS0001",
            pilot_ref="FM01",
            role="fireman",
            on=ARRIVAL,
        )
    visitors.assign_pilot(
        line_store,
        ACTOR,
        "VIS0001",
        pilot_ref="DR01",
        role="driver",
        on=ARRIVAL,
    )
    view = visitors.record_running_day(
        line_store,
        ACTOR,
        "VIS0001",
        run_on=date(2024, 9, 5),
        coal_kg=800,
        water_litres=4500,
    )
    day = view["running_day"]
    assert day["pilot"] == "DR01"
    assert day["hire_fee_cents"] == 120_000
    assert day["coal_cents"] == 40_000  # 800kg at 50c
    assert day["water_cents"] == 1350  # 4.5kL at $3.00
    assert day["day_total_cents"] == 161_350
    with pytest.raises(ConflictError, match="already has a running day"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 5)
        )
    with pytest.raises(ValidationError, match="between arrival"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 20)
        )


def test_damage_invoice_depart_settle(line_store: Store) -> None:
    setup_people(line_store)
    add_visit(line_store)
    arrive_on_site(line_store)
    prepare(line_store)
    for day in (5, 6, 12):
        visitors.record_running_day(
            line_store,
            ACTOR,
            "VIS0001",
            run_on=date(2024, 9, day),
            coal_kg=800,
            water_litres=4500,
        )
    with pytest.raises(ValidationError, match="share percent"):
        visitors.report_damage(
            line_store,
            ACTOR,
            "VIS0001",
            occurred_on=date(2024, 9, 6),
            description="Bent buffer beam",
            liability="shared",
            estimated_cost_cents=100_000,
        )
    damage = visitors.report_damage(
        line_store,
        ACTOR,
        "VIS0001",
        occurred_on=date(2024, 9, 6),
        description="Bent buffer beam",
        liability="shared",
        railway_share_percent=60,
        estimated_cost_cents=100_000,
    )
    assert damage["code"] == "VDAM0001"
    assert damage["railway_share_cents"] == 60_000
    visitors.book_movement(
        line_store,
        ACTOR,
        "VIS0001",
        direction="outbound",
        mode="low_loader",
        movement_on=DEPARTURE,
        carrier="Heavy Haul Ltd",
        capacity_kg=80_000,
        cost_cents=240_000,
        on=date(2024, 9, 10),
    )
    # The owner has not been told; the engine stays.
    with pytest.raises(ConflictError, match="not been notified"):
        visitors.depart(line_store, ACTOR, "VIS0001", on=DEPARTURE)
    with pytest.raises(ConflictError, match="notify before resolving"):
        visitors.resolve_damage(
            line_store,
            ACTOR,
            "VDAM0001",
            actual_cost_cents=90_000,
            resolved_on=date(2024, 9, 12),
        )
    visitors.notify_damage(line_store, ACTOR, "VDAM0001", notified_on=date(2024, 9, 7))
    view = visitors.depart(line_store, ACTOR, "VIS0001", on=DEPARTURE)
    assert view["status"] == "departed" and view["early_return"] is False
    # Three running days against a minimum of four: one shortfall day.
    invoice = visitors.invoice_summary(line_store, "VIS0001", on=DEPARTURE)
    assert invoice["running_days"] == 3
    assert invoice["hire_cents"] == 360_000
    assert invoice["shortfall_cents"] == 120_000
    assert invoice["transport_cents"] == 490_000
    assert invoice["coal_cents"] == 120_000
    assert invoice["water_cents"] == 4050
    assert invoice["damage_railway_cents"] == 60_000
    assert invoice["total_cents"] == 1_154_050
    assert invoice["balance_cents"] == 974_050
    with pytest.raises(ConflictError, match="unresolved"):
        visitors.settle(line_store, ACTOR, "VIS0001", on=DEPARTURE)
    resolved = visitors.resolve_damage(
        line_store,
        ACTOR,
        "VDAM0001",
        actual_cost_cents=90_000,
        resolved_on=date(2024, 9, 14),
    )
    assert resolved["railway_share_cents"] == 54_000
    invoice = visitors.invoice_summary(line_store, "VIS0001", on=DEPARTURE)
    assert invoice["total_cents"] == 1_148_050
    with pytest.raises(ConflictError, match="still owes"):
        visitors.settle(line_store, ACTOR, "VIS0001", on=DEPARTURE)
    with pytest.raises(ConflictError, match="overpays"):
        visitors.record_payment(
            line_store, ACTOR, "VIS0001", amount_cents=968_051, on=DEPARTURE
        )
    visitors.record_payment(
        line_store, ACTOR, "VIS0001", amount_cents=500_000, on=DEPARTURE
    )
    visitors.record_payment(
        line_store, ACTOR, "VIS0001", amount_cents=468_050, on=DEPARTURE
    )
    view = visitors.settle(line_store, ACTOR, "VIS0001", on=date(2024, 9, 15))
    assert view["status"] == "settled"
    assert view["balance_cents"] == 0 and view["refund_due_cents"] == 0


def test_extension_rules(line_store: Store) -> None:
    setup_people(line_store)
    add_visit(line_store)
    arrive_on_site(line_store)
    prepare(line_store)
    visitors.book_movement(
        line_store,
        ACTOR,
        "VIS0001",
        direction="outbound",
        mode="low_loader",
        movement_on=DEPARTURE,
        carrier="Heavy Haul Ltd",
        capacity_kg=80_000,
        cost_cents=240_000,
        on=ARRIVAL,
    )
    # Cover ends on departure day; it cannot stretch to the 18th.
    with pytest.raises(ConflictError, match="renew the cover"):
        visitors.extend(
            line_store,
            ACTOR,
            "VIS0001",
            new_departure_on=date(2024, 9, 18),
            on=ARRIVAL,
        )
    insure(line_store, starts_on=date(2024, 9, 1), expires_on=date(2024, 9, 30))
    # Now the booked outbound movement is in the way.
    with pytest.raises(ConflictError, match="cancel and rebook"):
        visitors.extend(
            line_store,
            ACTOR,
            "VIS0001",
            new_departure_on=date(2024, 9, 18),
            on=ARRIVAL,
        )
    visitors.cancel_movement(
        line_store, ACTOR, "VIS0001", direction="outbound", on=ARRIVAL
    )
    view = visitors.extend(
        line_store,
        ACTOR,
        "VIS0001",
        new_departure_on=date(2024, 9, 18),
        on=ARRIVAL,
    )
    assert view["departure_on"] == "2024-09-18" and view["visit_days"] == 15
    # DR01's ticket ends 2024-09-20; a further extension outruns him.
    with pytest.raises(ConflictError, match="expired"):
        visitors.extend(
            line_store,
            ACTOR,
            "VIS0001",
            new_departure_on=date(2024, 9, 21),
            on=ARRIVAL,
        )
    with pytest.raises(ValidationError, match="early departure"):
        visitors.extend(
            line_store,
            ACTOR,
            "VIS0001",
            new_departure_on=date(2024, 9, 17),
            on=ARRIVAL,
        )


def test_cancellation_tiers_and_refund(line_store: Store) -> None:
    assert visitors.cancellation_fee_percent(60) == 0
    assert visitors.cancellation_fee_percent(59) == 10
    assert visitors.cancellation_fee_percent(30) == 10
    assert visitors.cancellation_fee_percent(14) == 25
    assert visitors.cancellation_fee_percent(7) == 50
    assert visitors.cancellation_fee_percent(6) == 75
    add_visit(line_store)
    visitors.record_payment(line_store, ACTOR, "VIS0001", amount_cents=180_000, on=ON)
    visitors.book_movement(
        line_store,
        ACTOR,
        "VIS0001",
        direction="inbound",
        mode="low_loader",
        movement_on=date(2024, 9, 3),
        carrier="Heavy Haul Ltd",
        capacity_kg=80_000,
        cost_cents=250_000,
        on=ON,
    )
    # 20 days' notice: a quarter of planned hire, plus booked transport.
    view = visitors.cancel(
        line_store,
        ACTOR,
        "VIS0001",
        reason="owner withdrew",
        on=date(2024, 8, 15),
    )
    assert view["notice_days"] == 20
    assert view["cancellation_fee_percent"] == 25
    assert view["invoice"]["cancellation_fee_cents"] == 180_000 + 250_000
    assert view["balance_cents"] == 250_000
    show = visitors.show_visit(line_store, "VIS0001", on=date(2024, 8, 15))
    assert show["movements"][0]["status"] == "cancelled"
    # A second engine cancelled with long notice refunds the deposit.
    add_visit(
        line_store,
        loco_number="46100",
        exam_due=date(2025, 6, 1),
        arrival_on=date(2024, 12, 4),
        departure_on=date(2024, 12, 6),
        planned_running_days=2,
        min_running_days=0,
    )
    visitors.record_payment(line_store, ACTOR, "VIS0002", amount_cents=60_000, on=ON)
    view = visitors.cancel(line_store, ACTOR, "VIS0002", reason="gala moved", on=ON)
    assert view["invoice"]["cancellation_fee_cents"] == 0
    assert view["refund_due_cents"] == 60_000


def test_own_power_diesel_and_expiring_papers(line_store: Store) -> None:
    setup_people(line_store)
    # A diesel whose exam runs out mid-visit, arriving under own power.
    view = add_visit(
        line_store,
        owner_name="Eastfield Group",
        loco_number="D9000",
        loco_name=None,
        loco_class="Deltic",
        kind="diesel",
        wheel_arrangement="Co-Co",
        weight_kg=99_000,
        axle_count=6,
        boiler_cert_expires=None,
        exam_due=date(2024, 9, 10),
        transport_mode="own_power",
        planned_running_days=4,
        min_running_days=0,
    )
    assert view["expiring_during_visit"] == [
        {"visit": "VIS0001", "what": "exam", "expires_on": "2024-09-10"}
    ]
    with pytest.raises(ConflictError, match="insurance must be in force"):
        visitors.book_movement(
            line_store,
            ACTOR,
            "VIS0001",
            direction="inbound",
            mode="own_power",
            movement_on=ARRIVAL,
            on=ON,
        )
    insure(line_store)
    visitors.record_payment(line_store, ACTOR, "VIS0001", amount_cents=120_000, on=ON)
    visitors.book_movement(
        line_store,
        ACTOR,
        "VIS0001",
        direction="inbound",
        mode="own_power",
        movement_on=ARRIVAL,
        on=ON,
    )
    visitors.arrive(line_store, ACTOR, "VIS0001", on=ARRIVAL)
    prepare(line_store, axle_limit_kg=17_000)
    with pytest.raises(ValidationError, match="burns no coal"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 5), coal_kg=10
        )
    visitors.record_running_day(line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 5))
    # After the exam date the engine may not run, visit or no visit.
    with pytest.raises(FitnessError, match="exam overdue"):
        visitors.record_running_day(
            line_store, ACTOR, "VIS0001", run_on=date(2024, 9, 11)
        )
    due = visitors.due_list(line_store, on=date(2024, 9, 5))
    assert due["certs_expiring_during_visit"][0]["what"] == "exam"
    assert due["departing_within_week"] == []
    report = visitors.report(line_store, on=date(2024, 9, 5))
    assert report["by_status"] == {"on_site": 1}
    assert report["by_kind"] == {"diesel": 1}
    assert report["running_days"] == 1
    assert report["hire_cents"] == 120_000
    rows = visitors.list_visits(line_store, status="on_site", on=ON)
    assert [r["code"] for r in rows] == ["VIS0001"]
    with pytest.raises(ValidationError, match="status must be one of"):
        visitors.list_visits(line_store, status="maybe", on=ON)


def test_early_return_and_rail_freight(line_store: Store) -> None:
    setup_people(line_store)
    add_visit(line_store)
    arrive_on_site(line_store)
    prepare(line_store)
    visitors.record_running_day(
        line_store,
        ACTOR,
        "VIS0001",
        run_on=date(2024, 9, 5),
        coal_kg=800,
        water_litres=4500,
    )
    with pytest.raises(ConflictError, match="departs, it is not cancelled"):
        visitors.cancel(
            line_store,
            ACTOR,
            "VIS0001",
            reason="changed mind",
            on=date(2024, 9, 6),
        )
    visitors.book_movement(
        line_store,
        ACTOR,
        "VIS0001",
        direction="outbound",
        mode="low_loader",
        movement_on=DEPARTURE,
        carrier="Heavy Haul Ltd",
        capacity_kg=80_000,
        cost_cents=240_000,
        on=date(2024, 9, 6),
    )
    # Home two days early after one running day: three shortfall days
    # against the agreed minimum of four are still charged.
    view = visitors.depart(line_store, ACTOR, "VIS0001", on=date(2024, 9, 11))
    assert view["early_return"] is True
    assert view["invoice"]["shortfall_days"] == 3
    assert view["invoice"]["shortfall_cents"] == 360_000
    # A rail-freight visitor needs its consignment reference.
    add_visit(
        line_store,
        loco_number="9998",
        transport_mode="rail_freight",
        arrival_on=date(2024, 10, 2),
        departure_on=date(2024, 10, 4),
        planned_running_days=2,
        min_running_days=0,
    )
    with pytest.raises(ValidationError, match="consignment reference"):
        visitors.book_movement(
            line_store,
            ACTOR,
            "VIS0002",
            direction="inbound",
            mode="rail_freight",
            movement_on=date(2024, 10, 1),
            on=ON,
        )
    view = visitors.book_movement(
        line_store,
        ACTOR,
        "VIS0002",
        direction="inbound",
        mode="rail_freight",
        movement_on=date(2024, 10, 1),
        reference="RF-2024-441",
        cost_cents=90_000,
        on=ON,
    )
    assert view["movement"]["reference"] == "RF-2024-441"
    with pytest.raises(ValidationError, match="the agreement moves"):
        visitors.book_movement(
            line_store,
            ACTOR,
            "VIS0002",
            direction="outbound",
            mode="low_loader",
            movement_on=date(2024, 10, 4),
            carrier="Heavy Haul Ltd",
            capacity_kg=80_000,
            on=ON,
        )
