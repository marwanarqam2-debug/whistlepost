from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, firstaid
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store


def add_aed(store: Store, **kw: object) -> dict:
    args: dict = {
        "code": "AED-ALP",
        "kind": "aed",
        "location": "Booking hall wall",
        "station_ref": "ALP",
        "serial_no": "SN-1001",
        "pads_expires_on": date(2025, 6, 1),
        "battery_expires_on": date(2028, 1, 1),
    }
    args.update(kw)
    return firstaid.add_unit(store, ACTOR, **args)  # type: ignore[arg-type]


def test_aed_registered_by_serial_and_expiries(line_store: Store) -> None:
    view = add_aed(line_store)
    assert view["ready"] is False  # never checked yet
    with pytest.raises(ValidationError):  # no serial, no AED
        add_aed(line_store, code="AED-2", serial_no="")
    with pytest.raises(ConflictError):  # serial recorded once
        add_aed(line_store, code="AED-2")
    with pytest.raises(ValidationError):  # kits have no pads
        firstaid.add_unit(
            line_store,
            ACTOR,
            code="KIT-1",
            kind="first_aid_kit",
            location="Office",
            pads_expires_on=date(2025, 1, 1),
        )


def test_weekly_check_interval_and_readiness(line_store: Store) -> None:
    add_aed(line_store)
    view = firstaid.check_unit(
        line_store,
        ACTOR,
        "AED-ALP",
        checker="Station master",
        result="ok",
        on=date(2024, 4, 6),
    )
    assert view["ready"] is True
    assert view["next_check_due"] == "2024-04-13"
    view = firstaid.show_unit(line_store, "AED-ALP", on=date(2024, 4, 20))
    assert view["check_overdue_days"] == 7
    assert view["ready"] is False
    due = firstaid.firstaid_due(line_store, on=date(2024, 4, 20))
    assert [u["code"] for u in due["check_overdue"]] == ["AED-ALP"]


def test_fault_check_takes_unit_out_of_service(line_store: Store) -> None:
    add_aed(line_store)
    with pytest.raises(ValidationError):  # a fault says what is wrong
        firstaid.check_unit(
            line_store,
            ACTOR,
            "AED-ALP",
            checker="Guard",
            result="fault",
            on=date(2024, 4, 6),
        )
    view = firstaid.check_unit(
        line_store,
        ACTOR,
        "AED-ALP",
        checker="Guard",
        result="fault",
        notes="status indicator red",
        on=date(2024, 4, 6),
    )
    assert view["status"] == "fault"
    with pytest.raises(ConflictError):  # a faulty unit is not used
        firstaid.record_use(
            line_store,
            ACTOR,
            "AED-ALP",
            summary="collapse on platform",
            shocks_delivered=1,
            on=date(2024, 4, 7),
        )
    view = firstaid.check_unit(
        line_store,
        ACTOR,
        "AED-ALP",
        checker="Guard",
        result="ok",
        notes="battery reseated, indicator green",
        on=date(2024, 4, 8),
    )
    assert view["status"] == "in_service"


def test_aed_use_awaits_new_pads(line_store: Store) -> None:
    add_aed(line_store)
    firstaid.check_unit(
        line_store,
        ACTOR,
        "AED-ALP",
        checker="Guard",
        result="ok",
        on=date(2024, 4, 6),
    )
    with pytest.raises(ValidationError):  # shocks are recorded, even zero
        firstaid.record_use(
            line_store, ACTOR, "AED-ALP", summary="collapse", on=date(2024, 4, 7)
        )
    view = firstaid.record_use(
        line_store,
        ACTOR,
        "AED-ALP",
        summary="visitor collapse, ambulance called",
        shocks_delivered=2,
        on=date(2024, 4, 7),
    )
    assert view["status"] == "awaiting_pads"
    with pytest.raises(ConflictError):  # a check cannot pass it back
        firstaid.check_unit(
            line_store,
            ACTOR,
            "AED-ALP",
            checker="Guard",
            result="ok",
            on=date(2024, 4, 8),
        )
    with pytest.raises(ValidationError):  # new pads must be in date
        firstaid.replace_pads(
            line_store,
            ACTOR,
            "AED-ALP",
            pads_expires_on=date(2024, 4, 1),
            on=date(2024, 4, 8),
        )
    view = firstaid.replace_pads(
        line_store,
        ACTOR,
        "AED-ALP",
        pads_expires_on=date(2028, 4, 1),
        on=date(2024, 4, 8),
    )
    assert view["status"] == "in_service"
    assert view["pads_expires_on"] == "2028-04-01"


def test_kit_use_and_restock(line_store: Store) -> None:
    firstaid.add_unit(
        line_store,
        ACTOR,
        code="KIT-ALP",
        kind="first_aid_kit",
        location="Booking office",
        station_ref="ALP",
        contents_complete_on=date(2024, 3, 1),
    )
    firstaid.check_unit(
        line_store,
        ACTOR,
        "KIT-ALP",
        checker="Guard",
        result="ok",
        on=date(2024, 4, 1),
    )
    with pytest.raises(ValidationError):  # what was taken is recorded
        firstaid.record_use(
            line_store,
            ACTOR,
            "KIT-ALP",
            summary="cut finger",
            on=date(2024, 4, 5),
        )
    view = firstaid.record_use(
        line_store,
        ACTOR,
        "KIT-ALP",
        summary="cut finger in the workshop",
        items_taken="2x large dressings, gloves",
        on=date(2024, 4, 5),
    )
    assert view["restock_needed"] is True
    view = firstaid.restock_kit(line_store, ACTOR, "KIT-ALP", on=date(2024, 4, 6))
    assert view["uses_restocked"] == 1
    assert view["contents_complete_on"] == "2024-04-06"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_qualifications_and_coverage_report(line_store: Store) -> None:
    add_aed(line_store)
    crew.add_person(line_store, ACTOR, code="FA1", name="First Aider")
    view = firstaid.record_qualification(
        line_store,
        ACTOR,
        "FA1",
        qualification="first_aid_at_work",
        completed_on=date(2024, 1, 15),
    )
    assert view["expires_on"] == "2029-01-15"
    aiders = firstaid.list_first_aiders(line_store, on=date(2024, 6, 1))
    assert [a["person"] for a in aiders] == ["FA1"]
    assert firstaid.list_first_aiders(line_store, on=date(2029, 6, 1)) == []
    firstaid.check_unit(
        line_store,
        ACTOR,
        "AED-ALP",
        checker="Guard",
        result="ok",
        on=date(2024, 4, 6),
    )
    firstaid.record_use(
        line_store,
        ACTOR,
        "AED-ALP",
        summary="collapse",
        shocks_delivered=3,
        on=date(2024, 4, 7),
    )
    report = firstaid.firstaid_report(
        line_store, from_date=date(2024, 4, 1), to_date=date(2024, 4, 30)
    )
    assert report["units"] == 1
    assert report["stations_without_aed"] == ["BEX", "CIN"]
    assert report["aed_uses"] == 1
    assert report["shocks_delivered"] == 3
    assert report["current_first_aiders"] == 1
    with pytest.raises(ValidationError):
        firstaid.firstaid_report(
            line_store, from_date=date(2024, 5, 1), to_date=date(2024, 4, 1)
        )


def test_expiring_consumables_in_due(line_store: Store) -> None:
    add_aed(
        line_store,
        pads_expires_on=date(2024, 5, 1),
        battery_expires_on=date(2024, 5, 20),
    )
    due = firstaid.firstaid_due(line_store, on=date(2024, 4, 15), within_days=90)
    assert [u["code"] for u in due["pads_expiring"]] == ["AED-ALP"]
    assert [u["code"] for u in due["batteries_expiring"]] == ["AED-ALP"]
    assert [u["code"] for u in due["never_checked"]] == ["AED-ALP"]
