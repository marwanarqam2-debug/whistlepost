from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, uniforms
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 1)


def setup_people(store: Store) -> None:
    people = (
        ("GD01", "Gwen Guard", "guard", date(2027, 1, 1)),
        ("DR01", "Dan Driver", "driver", date(2027, 1, 1)),
        ("SM01", "Sue Stationmaster", "station_master", date(2027, 1, 1)),
        ("SG01", "Sid Signalman", "signalman", date(2027, 1, 1)),
        ("EX01", "Ed Expired", "guard", date(2026, 5, 31)),
    )
    for code, name, role, expires in people:
        crew.add_person(store, ACTOR, code=code, name=name)
        crew.grant_competency(
            store,
            ACTOR,
            code,
            role=role,
            assessed_on=date(2026, 1, 1),
            expires_on=expires,
        )
    crew.add_person(store, ACTOR, code="NV01", name="Nia Volunteer")


def setup_catalogue(store: Store) -> None:
    uniforms.add_garment(
        store,
        ACTOR,
        kind="jacket",
        size="42R",
        replacement_cost_cents=12000,
        cleaning_cost_cents=800,
        cleaning_days=3,
        stock_qty=3,
        on=ON,
    )
    uniforms.add_garment(
        store,
        ACTOR,
        kind="jacket",
        size="44R",
        replacement_cost_cents=12000,
        deposit_cents=5000,
        cleaning_cost_cents=800,
        stock_qty=1,
        on=ON,
    )
    uniforms.add_garment(
        store,
        ACTOR,
        kind="cap",
        size="M",
        replacement_cost_cents=3000,
        deposit_cents=1000,
        cleaning_cost_cents=200,
        cleaning_days=2,
        stock_qty=2,
        on=ON,
    )
    uniforms.add_garment(
        store,
        ACTOR,
        kind="footplate_coat",
        size="L",
        replacement_cost_cents=15000,
        stock_qty=1,
        on=ON,
    )
    uniforms.add_garment(
        store,
        ACTOR,
        kind="tie",
        size="OS",
        replacement_cost_cents=1500,
        deposit_cents=0,
        stock_qty=5,
        on=ON,
    )
    uniforms.add_garment(
        store,
        ACTOR,
        kind="signal_box_coat",
        size="L",
        replacement_cost_cents=10000,
        stock_qty=1,
        on=ON,
    )


def test_catalogue_rules(store: Store) -> None:
    setup_catalogue(store)
    jacket = uniforms.show_garment(store, "UNIF0001", on=ON)
    assert jacket["kind"] == "jacket" and jacket["size"] == "42R"
    # The deposit defaults to half the replacement cost.
    assert jacket["deposit_cents"] == 6000
    assert jacket["available"] == 3 and jacket["low_stock"] is False
    assert "guard" in jacket["roles"]
    tie = uniforms.show_garment(store, "UNIF0005", on=ON)
    assert tie["roles"] is None  # anyone may be issued a tie
    with pytest.raises(ConflictError, match="already catalogued"):
        uniforms.add_garment(
            store,
            ACTOR,
            kind="jacket",
            size="42r",
            replacement_cost_cents=12000,
            on=ON,
        )
    with pytest.raises(ValidationError, match="cannot exceed"):
        uniforms.add_garment(
            store,
            ACTOR,
            kind="cap",
            size="L",
            replacement_cost_cents=3000,
            deposit_cents=3001,
            on=ON,
        )
    with pytest.raises(ValidationError, match="invalid size"):
        uniforms.add_garment(
            store,
            ACTOR,
            kind="cap",
            size="extra large",
            replacement_cost_cents=3000,
            on=ON,
        )
    with pytest.raises(ValidationError, match="kind must be one of"):
        uniforms.add_garment(
            store, ACTOR, kind="kilt", size="M", replacement_cost_cents=3000, on=ON
        )
    view = uniforms.receive_stock(store, ACTOR, "UNIF0002", quantity=2, on=ON)
    assert view["stock_qty"] == 3 and view["available"] == 3
    rows = uniforms.list_garments(store, kind="jacket", on=ON)
    assert [r["code"] for r in rows] == ["UNIF0001", "UNIF0002"]
    low = uniforms.list_garments(store, low_only=True, on=ON)
    assert [r["code"] for r in low] == ["UNIF0004", "UNIF0006"]
    with pytest.raises(NotFoundError, match="no such uniform garment"):
        uniforms.show_garment(store, "UNIF9999", on=ON)
    with pytest.raises(ValidationError, match="actor"):
        uniforms.add_garment(
            store,
            None,
            kind="cap",
            size="S",
            replacement_cost_cents=3000,
            on=ON,
        )


def test_issue_role_rules(store: Store) -> None:
    setup_people(store)
    setup_catalogue(store)
    view = uniforms.issue(store, ACTOR, "UNIF0001", "GD01", on=ON)
    assert view["code"] == "UNIS0001"
    assert view["deposit_due_cents"] == 6000
    assert view["due_back_on"] == "2027-05-31"
    assert view["condition_out"] == "good"
    # One jacket per person; a second size is an exchange.
    with pytest.raises(ConflictError, match="already holds UNIS0001"):
        uniforms.issue(store, ACTOR, "UNIF0002", "GD01", on=ON)
    # Station dress does not go to the footplate, nor the reverse.
    with pytest.raises(ConflictError, match="holds none of the roles"):
        uniforms.issue(store, ACTOR, "UNIF0002", "DR01", on=ON)
    with pytest.raises(ConflictError, match="holds none of the roles"):
        uniforms.issue(store, ACTOR, "UNIF0004", "GD01", on=ON)
    # EX01's guard ticket ran out the day before.
    with pytest.raises(ConflictError, match="expired 2026-05-31"):
        uniforms.issue(store, ACTOR, "UNIF0002", "EX01", on=ON)
    # A tie goes to anyone active, competency or not.
    view = uniforms.issue(store, ACTOR, "UNIF0005", "NV01", on=ON)
    assert view["deposit_due_cents"] == 0
    uniforms.issue(store, ACTOR, "UNIF0004", "DR01", on=ON)
    uniforms.issue(store, ACTOR, "UNIF0006", "SG01", on=ON)
    # Caps: two on the shelf, the third applicant finds none.
    uniforms.issue(store, ACTOR, "UNIF0003", "GD01", on=ON)
    uniforms.issue(store, ACTOR, "UNIF0003", "DR01", on=ON)
    with pytest.raises(ConflictError, match="no cap size M on the shelf"):
        uniforms.issue(store, ACTOR, "UNIF0003", "SG01", on=ON)
    # Suspended and departed people are issued nothing.
    crew.set_person_status(store, ACTOR, "NV01", "suspended")
    with pytest.raises(ConflictError, match="not active"):
        uniforms.issue(store, ACTOR, "UNIF0005", "NV01", on=ON)
    crew.set_person_status(store, ACTOR, "SM01", "left")
    with pytest.raises(ConflictError, match="is left, not active"):
        uniforms.issue(store, ACTOR, "UNIF0002", "SM01", on=ON)
    with pytest.raises(ValidationError, match="due back after"):
        uniforms.issue(store, ACTOR, "UNIF0002", "GD01", due_back_on=ON, on=ON)


def test_deposit_laundry_and_refund(store: Store) -> None:
    setup_people(store)
    setup_catalogue(store)
    uniforms.issue(store, ACTOR, "UNIF0001", "GD01", on=ON)
    view = uniforms.pay(store, ACTOR, "UNIS0001", amount_cents=2500, on=ON)
    assert view["deposit_paid_cents"] == 2500
    assert view["deposit_outstanding_cents"] == 3500
    due = uniforms.due_list(store, on=ON)
    assert due["deposit_outstanding"] == [
        {"code": "UNIS0001", "person": "GD01", "amount_cents": 3500}
    ]
    with pytest.raises(ConflictError, match="overpays"):
        uniforms.pay(store, ACTOR, "UNIS0001", amount_cents=3501, on=ON)
    uniforms.pay(store, ACTOR, "UNIS0001", amount_cents=3500, on=ON)
    with pytest.raises(ConflictError, match="no deposit outstanding"):
        uniforms.pay(store, ACTOR, "UNIS0001", amount_cents=1, on=ON)
    garment = uniforms.show_garment(store, "UNIF0001", on=ON)
    assert garment["issued"] == 1 and garment["available"] == 2
    # Back in good order: full refund, and the jacket goes to laundry
    # rather than straight back on the shelf.
    view = uniforms.return_issue(
        store, ACTOR, "UNIS0001", condition="good", on=date(2026, 6, 10)
    )
    assert view["status"] == "returned" and view["refund_cents"] == 6000
    assert view["charge_cents"] == 0 and view["days_out"] == 9
    assert view["laundry"] == "LAUN0001"
    assert view["laundry_ready_on"] == "2026-06-13"
    garment = uniforms.show_garment(store, "UNIF0001", on=date(2026, 6, 10))
    assert garment["in_laundry"] == 1 and garment["available"] == 2
    with pytest.raises(ConflictError, match="not ready until 2026-06-13"):
        uniforms.collect_laundry(store, ACTOR, "LAUN0001", on=date(2026, 6, 12))
    due = uniforms.due_list(store, on=date(2026, 6, 13))
    assert due["laundry_ready"] == ["LAUN0001"]
    view = uniforms.collect_laundry(store, ACTOR, "LAUN0001", on=date(2026, 6, 13))
    assert view["status"] == "collected" and view["cost_cents"] == 800
    garment = uniforms.show_garment(store, "UNIF0001", on=date(2026, 6, 13))
    assert garment["available"] == 3 and garment["in_laundry"] == 0
    with pytest.raises(ConflictError, match="not issued"):
        uniforms.return_issue(store, ACTOR, "UNIS0001", on=date(2026, 6, 14))
    show = uniforms.show_issue(store, "UNIS0001", on=date(2026, 6, 14))
    assert [p["amount_cents"] for p in show["payment_rows"]] == [2500, 3500]
    report = uniforms.report(store, on=date(2026, 6, 14))
    assert report["deposits_held_cents"] == 0
    assert report["refunds_cents"] == 6000
    assert report["laundry_cost_cents"] == 800


def test_damage_loss_and_charges(store: Store) -> None:
    setup_people(store)
    setup_catalogue(store)
    # Damaged by default costs half the replacement, taken off the
    # deposit; the jacket is repaired via the laundry.
    uniforms.issue(store, ACTOR, "UNIF0001", "GD01", on=ON)
    uniforms.pay(store, ACTOR, "UNIS0001", amount_cents=6000, on=ON)
    view = uniforms.return_issue(
        store, ACTOR, "UNIS0001", condition="damaged", on=date(2026, 6, 10)
    )
    assert view["charge_cents"] == 6000 and view["refund_cents"] == 0
    assert view["laundry"] == "LAUN0001"
    # Lost costs the whole replacement; beyond the deposit is owed.
    uniforms.issue(store, ACTOR, "UNIF0003", "GD01", on=ON)
    uniforms.pay(store, ACTOR, "UNIS0002", amount_cents=1000, on=ON)
    view = uniforms.return_issue(
        store, ACTOR, "UNIS0002", condition="lost", on=date(2026, 6, 10)
    )
    assert view["status"] == "lost" and view["charge_cents"] == 3000
    assert view["charge_outstanding_cents"] == 2000 and view["laundry"] is None
    cap = uniforms.show_garment(store, "UNIF0003", on=ON)
    assert cap["written_off"] == 1 and cap["available"] == 1
    # No more uniform until the charge is settled.
    with pytest.raises(ConflictError, match="owes 2000 cents"):
        uniforms.issue(store, ACTOR, "UNIF0005", "GD01", on=date(2026, 6, 11))
    view = uniforms.pay(
        store, ACTOR, "UNIS0002", amount_cents=2000, on=date(2026, 6, 11)
    )
    assert view["charge_outstanding_cents"] == 0
    with pytest.raises(ConflictError, match="no charge outstanding"):
        uniforms.pay(store, ACTOR, "UNIS0002", amount_cents=1, on=ON)
    # A named charge, capped at replacement, beyond repair.
    uniforms.issue(store, ACTOR, "UNIF0002", "GD01", on=ON)
    uniforms.pay(store, ACTOR, "UNIS0003", amount_cents=5000, on=ON)
    with pytest.raises(ValidationError, match="exceeds the 12000-cent"):
        uniforms.return_issue(
            store,
            ACTOR,
            "UNIS0003",
            condition="damaged",
            charge_cents=12001,
            on=date(2026, 6, 12),
        )
    view = uniforms.return_issue(
        store,
        ACTOR,
        "UNIS0003",
        condition="damaged",
        charge_cents=2000,
        beyond_repair=True,
        on=date(2026, 6, 12),
    )
    assert view["refund_cents"] == 3000 and view["laundry"] is None
    jacket = uniforms.show_garment(store, "UNIF0002", on=ON)
    assert jacket["written_off"] == 1 and jacket["available"] == 0
    # Good and worn returns carry no charge, and cannot be written off.
    uniforms.issue(store, ACTOR, "UNIF0005", "NV01", on=ON)
    with pytest.raises(ValidationError, match="carries no charge"):
        uniforms.return_issue(
            store, ACTOR, "UNIS0004", condition="worn", charge_cents=100, on=ON
        )
    with pytest.raises(ValidationError, match="beyond repair"):
        uniforms.return_issue(
            store, ACTOR, "UNIS0004", condition="good", beyond_repair=True, on=ON
        )
    with pytest.raises(ValidationError, match="before it went out"):
        uniforms.return_issue(store, ACTOR, "UNIS0004", on=date(2026, 5, 1))


def test_exchange_moves_the_deposit(store: Store) -> None:
    setup_people(store)
    setup_catalogue(store)
    uniforms.issue(store, ACTOR, "UNIF0001", "GD01", on=ON)
    uniforms.pay(store, ACTOR, "UNIS0001", amount_cents=6000, on=ON)
    with pytest.raises(ValidationError, match="swaps size, not kind"):
        uniforms.exchange(store, ACTOR, "UNIS0001", "UNIF0003", on=ON)
    with pytest.raises(ValidationError, match="already held"):
        uniforms.exchange(store, ACTOR, "UNIS0001", "UNIF0001", on=ON)
    with pytest.raises(ValidationError, match="cannot be exchanged"):
        uniforms.exchange(store, ACTOR, "UNIS0001", "UNIF0002", condition="lost", on=ON)
    # 42R (deposit 6000, paid in full) for 44R (deposit 5000):
    # 5000 carries across, 1000 comes back on the spot.
    view = uniforms.exchange(store, ACTOR, "UNIS0001", "UNIF0002", on=ON)
    assert view["code"] == "UNIS0002" and view["exchanged_from"] == "UNIS0001"
    assert view["deposit_due_cents"] == 5000
    assert view["deposit_paid_cents"] == 5000
    assert view["deposit_outstanding_cents"] == 0
    assert view["exchange_refund_cents"] == 1000
    old = uniforms.show_issue(store, "UNIS0001", on=ON)
    assert old["status"] == "exchanged" and old["refund_cents"] == 1000
    jacket = uniforms.show_garment(store, "UNIF0001", on=ON)
    assert jacket["in_laundry"] == 1 and jacket["available"] == 2
    # Swapping back with default damage (6000) against 5000 held is
    # refused; a named smaller charge leaves a shortfall owing.
    with pytest.raises(ConflictError, match="must be settled"):
        uniforms.exchange(
            store, ACTOR, "UNIS0002", "UNIF0001", condition="damaged", on=ON
        )
    view = uniforms.exchange(
        store,
        ACTOR,
        "UNIS0002",
        "UNIF0001",
        condition="damaged",
        charge_cents=1000,
        on=ON,
    )
    assert view["code"] == "UNIS0003"
    assert view["deposit_paid_cents"] == 4000
    assert view["deposit_outstanding_cents"] == 2000
    assert view["exchange_refund_cents"] == 0
    show = uniforms.show_issue(store, "UNIS0003", on=ON)
    assert show["payment_rows"] == [
        {
            "kind": "deposit",
            "amount_cents": 4000,
            "method": "transfer",
            "paid_on": "2026-06-01",
        }
    ]


def test_leaving_overdue_and_report(store: Store) -> None:
    setup_people(store)
    setup_catalogue(store)
    uniforms.issue(
        store, ACTOR, "UNIF0001", "GD01", due_back_on=date(2026, 6, 20), on=ON
    )
    uniforms.pay(store, ACTOR, "UNIS0001", amount_cents=6000, on=ON)
    uniforms.issue(store, ACTOR, "UNIF0003", "GD01", on=ON)
    uniforms.pay(store, ACTOR, "UNIS0002", amount_cents=1000, on=ON)
    uniforms.issue(store, ACTOR, "UNIF0004", "DR01", on=ON)
    crew.set_person_status(store, ACTOR, "GD01", "left")
    later = date(2026, 6, 25)
    due = uniforms.due_list(store, on=later)
    assert due["overdue_returns"] == [
        {
            "code": "UNIS0001",
            "person": "GD01",
            "garment": "UNIF0001",
            "kind": "jacket",
            "due_back_on": "2026-06-20",
            "days_overdue": 5,
        }
    ]
    assert due["left_holding"] == [
        {
            "person": "GD01",
            "person_name": "Gwen Guard",
            "issues": ["UNIS0001", "UNIS0002"],
            "replacement_cents": 15000,
        }
    ]
    assert due["deposit_outstanding"] == [
        {"code": "UNIS0003", "person": "DR01", "amount_cents": 7500}
    ]
    rows = uniforms.list_issues(store, person_ref="GD01", on=later)
    assert [r["code"] for r in rows] == ["UNIS0001", "UNIS0002"]
    rows = uniforms.list_issues(store, overdue_only=True, on=later)
    assert [r["code"] for r in rows] == ["UNIS0001"]
    # A return from someone who has left is still accepted, gladly.
    view = uniforms.return_issue(store, ACTOR, "UNIS0001", on=later)
    assert view["refund_cents"] == 6000
    due = uniforms.due_list(store, on=later)
    assert due["left_holding"][0]["issues"] == ["UNIS0002"]
    report = uniforms.report(store, on=later)
    assert report["open_issues"] == 2
    assert report["deposits_held_cents"] == 1000
    assert report["deposits_outstanding_cents"] == 7500
    assert report["replacement_value_out_cents"] == 18000
    assert [e["person"] for e in report["outstanding_by_person"]] == [
        "DR01",
        "GD01",
    ]
    assert report["by_kind"]["jacket"]["in_laundry"] == 1
    assert report["by_kind"]["cap"]["issued"] == 1


def test_write_off_laundry_send_and_retire(store: Store) -> None:
    setup_people(store)
    setup_catalogue(store)
    view = uniforms.write_off(
        store, ACTOR, "UNIF0005", quantity=2, reason="moth damage", on=ON
    )
    assert view["written_off"] == 2 and view["available"] == 3
    with pytest.raises(ConflictError, match="only 3 of UNIF0005"):
        uniforms.write_off(store, ACTOR, "UNIF0005", quantity=4, reason="moths", on=ON)
    with pytest.raises(ValidationError, match="write-off reason"):
        uniforms.write_off(store, ACTOR, "UNIF0005", quantity=1, reason="", on=ON)
    # A shelf garment soiled in store goes for a clean first.
    view = uniforms.send_laundry(store, ACTOR, "UNIF0005", on=ON)
    assert view["code"] == "LAUN0001" and view["issue"] is None
    assert view["ready_on"] == "2026-06-04"
    tie = uniforms.show_garment(store, "UNIF0005", on=ON)
    assert tie["available"] == 2 and tie["in_laundry"] == 1
    with pytest.raises(ConflictError, match="still has 0 on issue"):
        uniforms.retire_garment(store, ACTOR, "UNIF0005", on=ON)
    uniforms.collect_laundry(store, ACTOR, "LAUN0001", on=date(2026, 6, 4))
    view = uniforms.retire_garment(store, ACTOR, "UNIF0005", on=ON)
    assert view["status"] == "retired"
    with pytest.raises(ConflictError, match="already retired"):
        uniforms.retire_garment(store, ACTOR, "UNIF0005", on=ON)
    with pytest.raises(ConflictError, match="retired from the catalogue"):
        uniforms.issue(store, ACTOR, "UNIF0005", "NV01", on=ON)
    with pytest.raises(ConflictError, match="retired from the catalogue"):
        uniforms.receive_stock(store, ACTOR, "UNIF0005", quantity=1, on=ON)
    rows = uniforms.list_laundry(store, status="collected", on=ON)
    assert [r["code"] for r in rows] == ["LAUN0001"]
    with pytest.raises(ValidationError):
        uniforms.list_issues(store, status="maybe", on=ON)
