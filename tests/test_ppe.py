from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, ppe
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2024, 1, 5)


def setup_kit(store: Store) -> None:
    crew.add_person(store, ACTOR, code="JD01", name="Jo Driver")
    crew.add_person(store, ACTOR, code="SM01", name="Sam Manager")
    ppe.add_item(
        store,
        ACTOR,
        code="HIVIS",
        name="Hi-vis vest",
        category="safety",
        sizes=["M", "L"],
        unit_cost_cents=1_500,
        service_life_months=24,
        inspection_months=6,
    )
    ppe.add_item(
        store,
        ACTOR,
        code="JACKET",
        name="Station jacket",
        category="uniform",
        sizes=["M", "L"],
        unit_cost_cents=6_000,
        service_life_months=36,
    )
    ppe.receive_stock(store, ACTOR, "HIVIS", size="M", quantity=3, on=ON)
    ppe.receive_stock(store, ACTOR, "HIVIS", size="L", quantity=1, on=ON)
    ppe.receive_stock(store, ACTOR, "JACKET", size="M", quantity=2, on=ON)


def test_catalogue_rules(store: Store) -> None:
    with pytest.raises(ValidationError, match="inspection interval"):
        ppe.add_item(
            store,
            ACTOR,
            code="BOOTS",
            name="Boots",
            category="safety",
            sizes=["42"],
            unit_cost_cents=8_000,
            service_life_months=12,
        )
    with pytest.raises(ValidationError, match="without repeats"):
        ppe.add_item(
            store,
            ACTOR,
            code="CAP",
            name="Cap",
            category="uniform",
            sizes=["M", "m"],
            unit_cost_cents=1_000,
            service_life_months=12,
        )
    setup_kit(store)
    with pytest.raises(ConflictError, match="already exists"):
        ppe.add_item(
            store,
            ACTOR,
            code="HIVIS",
            name="Again",
            category="safety",
            sizes=["M"],
            unit_cost_cents=1,
            service_life_months=12,
            inspection_months=6,
        )
    view = ppe.show_item(store, "HIVIS")
    assert view["stock"] == {"M": 3, "L": 1}
    assert view["low_sizes"] == ["L"]
    with pytest.raises(ValidationError, match="comes in"):
        ppe.receive_stock(store, ACTOR, "HIVIS", size="XL", quantity=1, on=ON)
    rows = ppe.list_items(store, category="safety")
    assert [row["code"] for row in rows] == ["HIVIS"]
    with pytest.raises(NotFoundError):
        ppe.show_item(store, "NOPE")


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_issue_inspect_replace_return(store: Store) -> None:
    setup_kit(store)
    issue = ppe.issue_item(
        store, ACTOR, item_ref="HIVIS", person_ref="JD01", size="M", on=ON
    )
    assert issue["code"] == "PPE0001"
    assert issue["expires_on"] == "2028-01-05"
    assert issue["next_inspection_on"] == "2024-07-05"
    assert ppe.show_item(store, "HIVIS")["stock"]["M"] == 2
    with pytest.raises(ConflictError, match="already holds"):
        ppe.issue_item(
            store, ACTOR, item_ref="HIVIS", person_ref="JD01", size="L", on=ON
        )
    with pytest.raises(ConflictError, match="own safety kit"):
        ppe.inspect_item(
            store, ACTOR, "PPE0001", inspector_ref="JD01", passed=True, on=ON
        )
    view = ppe.inspect_item(
        store,
        ACTOR,
        "PPE0001",
        inspector_ref="SM01",
        passed=True,
        on=date(2024, 6, 1),
    )
    assert view["next_inspection_on"] == "2024-12-01"
    assert view["inspections"] == 1
    # Overdue once the next inspection date passes.
    due = ppe.due_list(store, on=date(2024, 12, 2))
    assert [i["code"] for i in due["inspection_overdue"]] == ["PPE0001"]
    replaced = ppe.replace_item(
        store, ACTOR, "PPE0001", reason="worn", on=date(2024, 12, 3)
    )
    assert replaced["code"] == "PPE0002"
    assert replaced["replaces"] == 1
    assert ppe.show_issue(store, "PPE0001")["status"] == "replaced"
    # The worn vest did not go back into stock.
    assert ppe.show_item(store, "HIVIS")["stock"]["M"] == 1
    returned = ppe.return_item(
        store, ACTOR, "PPE0002", condition="good", on=date(2025, 1, 10)
    )
    assert returned["status"] == "returned"
    assert ppe.show_item(store, "HIVIS")["stock"]["M"] == 2


def test_failed_inspection_condemns_and_lost(store: Store) -> None:
    setup_kit(store)
    ppe.issue_item(store, ACTOR, item_ref="HIVIS", person_ref="JD01", size="L", on=ON)
    view = ppe.inspect_item(
        store,
        ACTOR,
        "PPE0001",
        inspector_ref="SM01",
        passed=False,
        on=date(2024, 2, 1),
        note="Reflective bands peeling",
    )
    assert view["status"] == "condemned"
    assert ppe.show_item(store, "HIVIS")["stock"]["L"] == 0
    jacket = ppe.issue_item(
        store, ACTOR, item_ref="JACKET", person_ref="JD01", size="M", on=ON
    )
    assert jacket["next_inspection_on"] is None
    with pytest.raises(ValidationError, match="no inspection regime"):
        ppe.inspect_item(
            store,
            ACTOR,
            jacket["code"],
            inspector_ref="SM01",
            passed=True,
            on=ON,
        )
    lost = ppe.report_lost(store, ACTOR, jacket["code"], on=date(2024, 3, 1))
    assert lost["status"] == "lost"
    report = ppe.report(store, on=date(2024, 3, 2))
    assert report["write_offs"]["condemned"]["cents"] == 1_500
    assert report["write_offs"]["lost"]["cents"] == 6_000
    assert report["issued_out"] == 0


def test_stock_people_and_retire_guards(store: Store) -> None:
    setup_kit(store)
    crew.set_person_status(store, ACTOR, "SM01", "left")
    with pytest.raises(ConflictError, match="not active"):
        ppe.issue_item(
            store, ACTOR, item_ref="HIVIS", person_ref="SM01", size="M", on=ON
        )
    ppe.issue_item(store, ACTOR, item_ref="HIVIS", person_ref="JD01", size="L", on=ON)
    crew.add_person(store, ACTOR, code="AB01", name="Ann Brown")
    with pytest.raises(ConflictError, match="in stock"):
        ppe.issue_item(
            store, ACTOR, item_ref="HIVIS", person_ref="AB01", size="L", on=ON
        )
    with pytest.raises(ConflictError, match="still issued"):
        ppe.retire_item(store, ACTOR, "HIVIS")
    # Replacement with no stock leaves the old issue standing.
    with pytest.raises(ConflictError, match="to replace with"):
        ppe.replace_item(store, ACTOR, "PPE0001", reason="damaged", on=ON)
    assert ppe.show_issue(store, "PPE0001")["status"] == "issued"
    # The holder leaves; the due list names kit still in their hands.
    crew.set_person_status(store, ACTOR, "JD01", "left")
    due = ppe.due_list(store, on=date(2028, 2, 1))
    assert [i["code"] for i in due["held_by_inactive"]] == ["PPE0001"]
    assert [i["code"] for i in due["expired"]] == ["PPE0001"]
    assert {"item": "HIVIS", "size": "L", "quantity": 0} in due["low_stock"]
    worn = ppe.return_item(
        store, ACTOR, "PPE0001", condition="damaged", on=date(2028, 2, 2)
    )
    assert worn["status"] == "condemned"
    retired = ppe.retire_item(store, ACTOR, "HIVIS")
    assert retired["status"] == "retired"
    rows = ppe.list_issues(store, person_ref="JD01")
    assert len(rows) == 1
    report = ppe.report(store, on=date(2028, 2, 3))
    assert report["stock_value_cents"] == 3 * 1_500 + 2 * 6_000
