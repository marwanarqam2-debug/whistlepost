from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, waste
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="YARD1", name="Yusuf Yard")
    waste.add_carrier(
        store,
        ACTOR,
        code="SKIPCO",
        name="SkipCo Ltd",
        licence_no="CBDU-123456",
        licence_expires=date(2027, 3, 31),
        registered_on=ON,
    )
    waste.add_carrier(
        store,
        ACTOR,
        code="HAZCO",
        name="HazCo Environmental",
        licence_no="CBDU-789012",
        licence_expires=date(2026, 12, 31),
        hazardous_licensed=True,
        registered_on=ON,
    )


def add_streams(store: Store) -> None:
    waste.add_stream(
        store,
        ACTOR,
        code="GEN-ALP",
        name="General waste skip, Alport yard",
        category="general",
        station_ref="ALP",
        container="skip",
        capacity_kg=2000,
        registered_on=ON,
    )
    waste.add_stream(
        store,
        ACTOR,
        code="OIL-ALP",
        name="Waste oil tank, loco shed",
        category="oil",
        station_ref="ALP",
        container="tank",
        capacity_kg=1000,
        registered_on=ON,
    )
    waste.add_stream(
        store,
        ACTOR,
        code="GLS-ALP",
        name="Glass bin, buffet",
        category="glass",
        station_ref="ALP",
        container="bin",
        capacity_kg=500,
        registered_on=ON,
    )


def test_stream_registration_rules(line_store: Store):
    setup_world(line_store)
    with pytest.raises(ValidationError, match="kept sealed"):
        waste.add_stream(
            line_store,
            ACTOR,
            code="OIL-BAD",
            name="Oil in an open skip",
            category="oil",
            station_ref="ALP",
            container="skip",
            capacity_kg=1000,
        )
    add_streams(line_store)
    view = waste.show_stream(line_store, "OIL-ALP", on=ON)
    assert view["hazardous"] is True
    assert view["max_storage_days"] == 90
    assert view["stored_kg"] == 0
    with pytest.raises(ConflictError, match="already exists"):
        add_streams(line_store)
    with pytest.raises(NotFoundError):
        waste.show_stream(line_store, "NOPE")


def test_deposits_fill_but_never_overfill(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    view = waste.deposit(
        line_store,
        ACTOR,
        "GEN-ALP",
        kg=1500,
        by_ref="YARD1",
        on=ON,
        source_note="gala weekend litter",
    )
    assert view["stored_kg"] == 1500
    assert view["fill_percent"] == 75
    with pytest.raises(ConflictError, match="will not fit"):
        waste.deposit(line_store, ACTOR, "GEN-ALP", kg=600, by_ref="YARD1", on=ON)
    view = waste.deposit(line_store, ACTOR, "GEN-ALP", kg=300, by_ref="YARD1", on=ON)
    assert view["fill_percent"] == 90
    due = waste.due_list(line_store, on=ON)
    assert due["collections_due"][0]["stream"] == "GEN-ALP"


def test_storage_clock_runs_from_oldest_deposit(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    waste.deposit(line_store, ACTOR, "GEN-ALP", kg=100, by_ref="YARD1", on=ON)
    view = waste.show_stream(line_store, "GEN-ALP", on=date(2026, 7, 20))
    # General waste may sit 30 days: deposited 6 June, due 6 July.
    assert view["storage_due_on"] == "2026-07-06"
    assert view["storage_overdue"] is True
    due = waste.due_list(line_store, on=date(2026, 7, 20))
    assert any(c["stream"] == "GEN-ALP" for c in due["collections_due"])


def test_collection_empties_and_records_duty_of_care(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    waste.deposit(line_store, ACTOR, "GEN-ALP", kg=1800, by_ref="YARD1", on=ON)
    with pytest.raises(ValidationError, match="cannot collect"):
        waste.collect(
            line_store,
            ACTOR,
            "GEN-ALP",
            carrier_ref="SKIPCO",
            kg=1900,
            destination="County transfer station",
            on=date(2026, 6, 20),
        )
    view = waste.collect(
        line_store,
        ACTOR,
        "GEN-ALP",
        carrier_ref="SKIPCO",
        destination="County transfer station",
        cost_cents=14500,
        ticket_ref="WT-991",
        on=date(2026, 6, 20),
    )
    assert view["stored_kg"] == 0
    assert view["collection"]["kg"] == 1800
    assert view["collection"]["carrier"] == "SKIPCO"
    with pytest.raises(ConflictError, match="nothing to collect"):
        waste.collect(
            line_store,
            ACTOR,
            "GEN-ALP",
            carrier_ref="SKIPCO",
            destination="County transfer station",
            on=date(2026, 6, 21),
        )
    carriers = waste.list_carriers(line_store, on=ON)
    skipco = next(c for c in carriers if c["code"] == "SKIPCO")
    assert skipco["collected_kg"] == 1800
    assert skipco["charged_cents"] == 14500


def test_hazardous_waste_needs_licensed_carrier_and_note(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    waste.deposit(
        line_store,
        ACTOR,
        "OIL-ALP",
        kg=400,
        by_ref="YARD1",
        on=ON,
        source_note="7802 oil change",
    )
    with pytest.raises(ConflictError, match="not licensed for hazardous"):
        waste.collect(
            line_store,
            ACTOR,
            "OIL-ALP",
            carrier_ref="SKIPCO",
            destination="Oil reprocessor",
            consignment_note="HAZ-001",
            on=date(2026, 6, 20),
        )
    with pytest.raises(ValidationError, match="consignment note"):
        waste.collect(
            line_store,
            ACTOR,
            "OIL-ALP",
            carrier_ref="HAZCO",
            destination="Oil reprocessor",
            on=date(2026, 6, 20),
        )
    view = waste.collect(
        line_store,
        ACTOR,
        "OIL-ALP",
        carrier_ref="HAZCO",
        destination="Oil reprocessor",
        consignment_note="HAZ-001",
        cost_cents=22000,
        on=date(2026, 6, 20),
    )
    assert view["stored_kg"] == 0
    report = waste.report(line_store, on=ON)
    assert report["hazardous_collections"] == 1


def test_expired_or_suspended_carrier_is_refused(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    waste.deposit(line_store, ACTOR, "GEN-ALP", kg=100, by_ref="YARD1", on=ON)
    with pytest.raises(ConflictError, match="licence expired"):
        waste.collect(
            line_store,
            ACTOR,
            "GEN-ALP",
            carrier_ref="SKIPCO",
            destination="County transfer station",
            on=date(2027, 4, 1),
        )
    waste.set_carrier_status(
        line_store, ACTOR, "SKIPCO", "suspended", reason="fly-tipping complaint", on=ON
    )
    with pytest.raises(ConflictError, match="is suspended"):
        waste.collect(
            line_store,
            ACTOR,
            "GEN-ALP",
            carrier_ref="SKIPCO",
            destination="County transfer station",
            on=date(2026, 6, 20),
        )
    # Renewal must actually extend the licence.
    waste.set_carrier_status(
        line_store, ACTOR, "SKIPCO", "active", reason="complaint cleared", on=ON
    )
    with pytest.raises(ValidationError, match="extends the licence"):
        waste.renew_licence(
            line_store,
            ACTOR,
            "SKIPCO",
            licence_no="CBDU-123456",
            licence_expires=date(2027, 3, 31),
            on=ON,
        )
    view = waste.renew_licence(
        line_store,
        ACTOR,
        "SKIPCO",
        licence_no="CBDU-123456",
        licence_expires=date(2028, 3, 31),
        on=ON,
    )
    assert view["licence_expires"] == "2028-03-31"


def test_contamination_taints_the_recycling_rate(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    waste.deposit(line_store, ACTOR, "GLS-ALP", kg=300, by_ref="YARD1", on=ON)
    with pytest.raises(ValidationError, match="what contaminated"):
        waste.deposit(
            line_store,
            ACTOR,
            "GLS-ALP",
            kg=50,
            by_ref="YARD1",
            on=ON,
            contaminated=True,
        )
    view = waste.deposit(
        line_store,
        ACTOR,
        "GLS-ALP",
        kg=50,
        by_ref="YARD1",
        on=ON,
        source_note="food waste tipped in the glass bin",
        contaminated=True,
    )
    assert view["contaminated"] is True
    waste.deposit(line_store, ACTOR, "GEN-ALP", kg=650, by_ref="YARD1", on=ON)
    waste.collect(
        line_store,
        ACTOR,
        "GLS-ALP",
        carrier_ref="SKIPCO",
        destination="Glass recycler",
        on=date(2026, 6, 20),
    )
    waste.collect(
        line_store,
        ACTOR,
        "GEN-ALP",
        carrier_ref="SKIPCO",
        destination="County transfer station",
        on=date(2026, 6, 20),
    )
    report = waste.report(line_store, on=ON)
    # The tainted glass load does not count as recycling.
    assert report["collected_kg"] == 1000
    assert report["recycled_kg"] == 0
    assert report["recycling_rate_percent"] == 0
    # A clean glass load does.
    waste.deposit(line_store, ACTOR, "GLS-ALP", kg=500, by_ref="YARD1", on=ON)
    waste.collect(
        line_store,
        ACTOR,
        "GLS-ALP",
        carrier_ref="SKIPCO",
        destination="Glass recycler",
        on=date(2026, 6, 25),
    )
    report = waste.report(line_store, on=ON)
    assert report["recycled_kg"] == 500
    assert report["recycling_rate_percent"] == 33


def test_closing_a_stream_with_waste_in_it_is_refused(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    waste.deposit(line_store, ACTOR, "GEN-ALP", kg=10, by_ref="YARD1", on=ON)
    with pytest.raises(ConflictError, match="still holds"):
        waste.set_stream_status(
            line_store, ACTOR, "GEN-ALP", "closed", reason="skip removed", on=ON
        )
    waste.collect(
        line_store,
        ACTOR,
        "GEN-ALP",
        carrier_ref="SKIPCO",
        destination="County transfer station",
        on=ON,
    )
    view = waste.set_stream_status(
        line_store, ACTOR, "GEN-ALP", "closed", reason="skip removed", on=ON
    )
    assert view["status"] == "closed"
    with pytest.raises(ConflictError, match="is closed"):
        waste.deposit(line_store, ACTOR, "GEN-ALP", kg=10, by_ref="YARD1", on=ON)


def test_licence_expiry_warning_and_filters(line_store: Store):
    setup_world(line_store)
    add_streams(line_store)
    due = waste.due_list(line_store, on=date(2026, 11, 15))
    expiring = {entry["carrier"] for entry in due["licences_expiring"]}
    assert expiring == {"HAZCO"}
    assert len(waste.list_streams(line_store, category="oil", on=ON)) == 1
    assert len(waste.list_streams(line_store, station_ref="ALP", on=ON)) == 3
    assert len(waste.list_carriers(line_store, status="active", on=ON)) == 2
    report = waste.report(line_store, on=ON)
    assert report["streams"] == 3
    assert report["by_category"]["oil"]["deposited_kg"] == 0
