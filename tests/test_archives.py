from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import archives, billing, crew
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 6, 1)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="CON01", name="Cora Conservator")
    crew.add_person(store, ACTOR, code="CON02", name="Carl Conservator")
    archives.add_location(
        store,
        ACTOR,
        code="STORE1",
        name="Archive store",
        building="Goods shed",
        room="Bay 2",
        station_ref="ALP",
        env_class="controlled",
        capacity_items=10,
        on=ON,
    )
    archives.add_location(
        store,
        ACTOR,
        code="SHED",
        name="Overflow shed",
        building="Yard hut",
        env_class="uncontrolled",
        capacity_items=5,
        on=ON,
    )
    archives.add_location(
        store,
        ACTOR,
        code="VAULT",
        name="Document vault",
        building="Station house",
        room="Cellar",
        station_ref="ALP",
        env_class="cold_store",
        capacity_items=2,
        on=ON,
    )


def accession(store: Store, title: str = "Working timetable 1962", **kw) -> dict:
    defaults = dict(
        category="document",
        location_ref="STORE1",
        condition="fair",
        valuation_cents=10_000,
        provenance="found in the booking office",
        on=ON,
    )
    defaults.update(kw)
    return archives.accession_item(store, ACTOR, title=title, **defaults)


def catalogued(store: Store, title: str = "Working timetable 1962", **kw) -> dict:
    item = accession(store, title, **kw)
    return archives.set_item_status(store, ACTOR, item["code"], "catalogued", on=ON)


def loan_with(store: Store, item: str = "ARC0001", cover: int = 12_500, **kw) -> dict:
    loan = archives.create_loan(
        store,
        ACTOR,
        borrower_name=kw.pop("borrower", "County Museum"),
        starts_on=kw.pop("starts_on", date(2024, 7, 1)),
        ends_on=kw.pop("ends_on", date(2024, 9, 30)),
        insurance_cover_cents=cover,
        on=ON,
        **kw,
    )
    archives.add_loan_line(store, ACTOR, loan["code"], item_ref=item, on=ON)
    return archives.show_loan(store, loan["code"], on=ON)


def dispatched(
    store: Store, item: str = "ARC0001", condition: str = "fair", cover: int = 12_500
) -> dict:
    loan = loan_with(store, item, cover=cover)
    archives.agree_loan(store, ACTOR, loan["code"], on=ON)
    archives.check_out_line(
        store,
        ACTOR,
        loan["code"],
        item_ref=item,
        condition_out=condition,
        on=date(2024, 6, 25),
    )
    return archives.dispatch_loan(store, ACTOR, loan["code"], on=date(2024, 6, 25))


def test_location_rules_and_defaults(line_store: Store):
    setup_world(line_store)
    view = archives.show_location(line_store, "STORE1", on=ON)
    assert view["station"] == "ALP"
    assert view["env_class"] == "controlled"
    # Controlled defaults: 16-21C, 40-55% humidity.
    assert (view["temp_min"], view["temp_max"]) == ("16.0C", "21.0C")
    assert (view["humidity_min_pct"], view["humidity_max_pct"]) == (40, 55)
    assert view["occupancy"] == 0
    assert view["near_capacity"] is False
    vault = archives.show_location(line_store, "VAULT", on=ON)
    assert (vault["temp_min_tenths_c"], vault["temp_max_tenths_c"]) == (20, 80)
    custom = archives.add_location(
        line_store,
        ACTOR,
        code="CAB1",
        name="Photo cabinet",
        building="Station house",
        env_class="controlled",
        capacity_items=4,
        temp_min_tenths_c=100,
        temp_max_tenths_c=180,
        humidity_min_pct=30,
        humidity_max_pct=45,
        on=ON,
    )
    assert custom["temp_max"] == "18.0C"
    with pytest.raises(ConflictError, match="already exists"):
        archives.add_location(
            line_store,
            ACTOR,
            code="STORE1",
            name="Again",
            building="Shed",
            capacity_items=1,
            on=ON,
        )
    with pytest.raises(ValidationError, match="env_class"):
        archives.add_location(
            line_store,
            ACTOR,
            code="BAD1",
            name="Bad",
            building="Shed",
            env_class="damp",
            capacity_items=1,
            on=ON,
        )
    with pytest.raises(ValidationError, match="temperature minimum"):
        archives.add_location(
            line_store,
            ACTOR,
            code="BAD2",
            name="Bad",
            building="Shed",
            capacity_items=1,
            temp_min_tenths_c=300,
            temp_max_tenths_c=200,
            on=ON,
        )
    with pytest.raises(ValidationError, match="humidity minimum"):
        archives.add_location(
            line_store,
            ACTOR,
            code="BAD3",
            name="Bad",
            building="Shed",
            capacity_items=1,
            humidity_min_pct=70,
            humidity_max_pct=40,
            on=ON,
        )
    with pytest.raises(NotFoundError):
        archives.add_location(
            line_store,
            ACTOR,
            code="BAD4",
            name="Bad",
            building="Shed",
            station_ref="NOPE",
            capacity_items=1,
            on=ON,
        )
    with pytest.raises(ValidationError, match="actor"):
        archives.add_location(
            line_store,
            None,
            code="BAD5",
            name="Bad",
            building="Shed",
            capacity_items=1,
            on=ON,
        )
    assert [loc["code"] for loc in archives.list_locations(line_store, on=ON)] == [
        "CAB1",
        "SHED",
        "STORE1",
        "VAULT",
    ]
    assert len(archives.list_locations(line_store, env_class="controlled", on=ON)) == 2
    assert len(archives.list_locations(line_store, station_ref="ALP", on=ON)) == 2
    with pytest.raises(ValidationError, match="status"):
        archives.list_locations(line_store, status="open", on=ON)


def test_location_retirement_and_capacity(line_store: Store):
    setup_world(line_store)
    accession(line_store)
    accession(line_store, "Second timetable")
    # VAULT holds two; the third item cannot be shelved there.
    accession(line_store, "Ledger", location_ref="VAULT")
    accession(line_store, "Minute book", location_ref="VAULT")
    view = archives.show_location(line_store, "VAULT", on=ON)
    assert view["occupancy"] == 2
    assert view["free_spaces"] == 0
    assert view["occupancy_percent"] == 100.0
    assert view["near_capacity"] is True
    with pytest.raises(ConflictError, match="is full"):
        accession(line_store, "One too many", location_ref="VAULT")
    with pytest.raises(ConflictError, match="still holds 2 items"):
        archives.set_location_status(
            line_store, ACTOR, "VAULT", "retired", reason="flood risk", on=ON
        )
    # Moving out frees the shelf; a retired store takes nothing new.
    archives.move_item(
        line_store,
        ACTOR,
        "ARC0003",
        location_ref="STORE1",
        reason="vault full",
        on=ON,
    )
    archives.move_item(
        line_store,
        ACTOR,
        "ARC0004",
        location_ref="STORE1",
        reason="vault full",
        on=ON,
    )
    view = archives.set_location_status(
        line_store, ACTOR, "VAULT", "retired", reason="flood risk", on=ON
    )
    assert view["status"] == "retired"
    with pytest.raises(ConflictError, match="is retired"):
        accession(line_store, "Ledger again", location_ref="VAULT")
    with pytest.raises(TransitionError):
        archives.set_location_status(
            line_store, ACTOR, "VAULT", "retired", reason="again", on=ON
        )
    archives.set_location_status(
        line_store, ACTOR, "VAULT", "active", reason="drained", on=ON
    )
    assert archives.show_location(line_store, "VAULT", on=ON)["status"] == "active"


def test_sensitive_material_and_moves(line_store: Store):
    setup_world(line_store)
    # Photos and fragile objects cannot live in the uncontrolled shed.
    with pytest.raises(ConflictError, match="uncontrolled"):
        accession(line_store, "Platform photo", category="photo", location_ref="SHED")
    with pytest.raises(ConflictError, match="uncontrolled"):
        accession(
            line_store,
            "Cracked lamp",
            category="object",
            condition="fragile",
            location_ref="SHED",
        )
    lamp = accession(
        line_store,
        "Oil lamp",
        category="object",
        location_ref="SHED",
        valuation_cents=5_000,
    )
    assert lamp["location"] == "SHED"
    with pytest.raises(ValidationError, match="already in SHED"):
        archives.move_item(
            line_store,
            ACTOR,
            lamp["code"],
            location_ref="SHED",
            reason="nowhere",
            on=ON,
        )
    with pytest.raises(ConflictError, match="uncontrolled"):
        photo = accession(line_store, "Signal box photo", category="photo")
        archives.move_item(
            line_store,
            ACTOR,
            photo["code"],
            location_ref="SHED",
            reason="overflow",
            on=ON,
        )
    view = archives.move_item(
        line_store,
        ACTOR,
        lamp["code"],
        location_ref="STORE1",
        reason="display prep",
        on=ON,
    )
    assert view["location"] == "STORE1"
    # A displayed item stays put until it comes back to the catalogue.
    catalogued(line_store, "Poster", category="artwork")
    archives.set_item_status(line_store, ACTOR, "ARC0003", "on_display", on=ON)
    with pytest.raises(ConflictError, match="on_display"):
        archives.move_item(
            line_store, ACTOR, "ARC0003", location_ref="VAULT", reason="rotate", on=ON
        )


def test_environmental_readings(line_store: Store):
    setup_world(line_store)
    fine = archives.record_reading(
        line_store,
        ACTOR,
        "STORE1",
        taken_on=ON,
        temp_tenths_c=185,
        humidity_pct=48,
        on=ON,
    )
    assert fine["code"] == "AEV0001"
    assert fine["excursion"] is False
    assert fine["temperature"] == "18.5C"
    bad = archives.record_reading(
        line_store,
        ACTOR,
        "STORE1",
        taken_on=date(2024, 6, 2),
        temp_tenths_c=245,
        humidity_pct=70,
        notes="heatwave",
        on=date(2024, 6, 2),
    )
    assert bad["excursion"] is True
    assert bad["excursion_reasons"] == [
        "temperature 24.5C above maximum 21.0C",
        "humidity 70% above maximum 55%",
    ]
    cold = archives.record_reading(
        line_store,
        ACTOR,
        "VAULT",
        taken_on=ON,
        temp_tenths_c=0,
        humidity_pct=20,
        on=ON,
    )
    assert any("below minimum" in r for r in cold["excursion_reasons"])
    with pytest.raises(ValidationError, match="future"):
        archives.record_reading(
            line_store,
            ACTOR,
            "STORE1",
            taken_on=date(2024, 6, 3),
            temp_tenths_c=180,
            humidity_pct=45,
            on=ON,
        )
    with pytest.raises(ValidationError, match="humidity_pct"):
        archives.record_reading(
            line_store,
            ACTOR,
            "STORE1",
            taken_on=ON,
            temp_tenths_c=180,
            humidity_pct=101,
            on=ON,
        )
    excursions = archives.list_readings(
        line_store, excursions_only=True, on=date(2024, 6, 2)
    )
    assert [r["code"] for r in excursions] == ["AEV0003", "AEV0002"]
    view = archives.show_location(line_store, "STORE1", on=date(2024, 6, 2))
    assert view["latest_reading_on"] == "2024-06-02"
    assert view["latest_excursion"] is True
    assert view["excursions_30d"] == 1
    assert len(view["recent_readings"]) == 2
    # Pure helper agrees with the stored judgement.
    location = archives.get_location(line_store, "STORE1")
    assert archives.excursion_reasons(location, 185, 48) == []
    assert len(archives.excursion_reasons(location, 100, 90)) == 2


def test_insurance_is_derived(line_store: Store):
    # A quarter uplift, rounded up; fragile items carry a half.
    assert archives.insurance_value_cents(10_000) == 12_500
    assert archives.insurance_value_cents(10_001) == 12_502
    assert archives.insurance_value_cents(10_000, "fragile") == 15_000
    assert archives.insurance_value_cents(0, "fragile") == 0
    with pytest.raises(ValidationError, match="condition"):
        archives.insurance_value_cents(100, "mint")
    setup_world(line_store)
    item = accession(line_store, valuation_cents=10_001)
    assert item["insurance_cents"] == 12_502
    assert item["insurance"] == "$125.02"
    view = archives.revalue_item(
        line_store,
        ACTOR,
        item["code"],
        valuation_cents=20_000,
        reason="auction comparable",
        on=ON,
    )
    assert view["insurance_cents"] == 25_000
    with pytest.raises(ValidationError, match="revaluation reason"):
        archives.revalue_item(
            line_store, ACTOR, item["code"], valuation_cents=1, reason=" ", on=ON
        )


def test_accession_and_catalogue_gates(line_store: Store):
    setup_world(line_store)
    billing.add_customer(
        line_store, ACTOR, name="E. Hart", kind="individual", code="DON01"
    )
    item = accession(line_store, donor_customer_ref="DON01", provenance="")
    assert item["code"] == "ARC0001"
    assert item["donor"] == "DON01"
    assert item["status"] == "accessioned"
    assert (
        archives.set_item_status(line_store, ACTOR, "ARC0001", "catalogued", on=ON)[
            "status"
        ]
        == "catalogued"
    )
    # No donor and no provenance: cataloguing is refused.
    accession(line_store, "Mystery box", category="object", provenance="")
    with pytest.raises(ConflictError, match="no donor or provenance"):
        archives.set_item_status(line_store, ACTOR, "ARC0002", "catalogued", on=ON)
    with pytest.raises(ValidationError, match="category"):
        accession(line_store, "Bad", category="vehicle")
    with pytest.raises(ValidationError, match="condition"):
        accession(line_store, "Bad", condition="mint")
    with pytest.raises(ValidationError, match="future"):
        accession(line_store, "Bad", acquired_on=date(2024, 7, 1))
    with pytest.raises(NotFoundError):
        accession(line_store, "Bad", donor_customer_ref="NOPE")
    with pytest.raises(NotFoundError):
        archives.show_item(line_store, "ARC9999", on=ON)
    # Audit rows land with every mutation.
    row = line_store.one(
        "SELECT COUNT(*) AS n FROM audit_log WHERE entity = 'archives_items'"
    )
    assert row is not None and int(row["n"]) >= 3


def test_item_state_machine(line_store: Store):
    setup_world(line_store)
    accession(line_store)
    with pytest.raises(TransitionError):
        archives.set_item_status(line_store, ACTOR, "ARC0001", "on_display", on=ON)
    with pytest.raises(ValidationError, match="unknown archive item status"):
        archives.set_item_status(line_store, ACTOR, "ARC0001", "lost", on=ON)
    archives.set_item_status(line_store, ACTOR, "ARC0001", "catalogued", on=ON)
    # Loan/conservation/deaccession states have their own workflows.
    for status, route in (
        ("on_loan", "dispatch a loan"),
        ("in_conservation", "conservation treatment"),
    ):
        with pytest.raises(ConflictError, match=route):
            archives.set_item_status(line_store, ACTOR, "ARC0001", status, on=ON)
    view = archives.set_item_status(line_store, ACTOR, "ARC0001", "on_display", on=ON)
    assert view["status"] == "on_display"
    archives.set_item_status(line_store, ACTOR, "ARC0001", "catalogued", on=ON)
    with pytest.raises(ValidationError, match="withdraw reason"):
        archives.set_item_status(line_store, ACTOR, "ARC0001", "withdrawn", on=ON)
    view = archives.set_item_status(
        line_store,
        ACTOR,
        "ARC0001",
        "withdrawn",
        reason="water damage suspected",
        on=ON,
    )
    assert view["status_reason"] == "water damage suspected"
    view = archives.set_item_status(line_store, ACTOR, "ARC0001", "catalogued", on=ON)
    assert view["status_reason"] == ""
    # Poor and fragile items need conservation before display.
    catalogued(line_store, "Torn poster", category="artwork", condition="poor")
    with pytest.raises(ConflictError, match="needs conservation"):
        archives.set_item_status(line_store, ACTOR, "ARC0002", "on_display", on=ON)
    rows = archives.list_items(line_store, status="catalogued", on=ON)
    assert [r["code"] for r in rows] == ["ARC0001", "ARC0002"]
    assert len(archives.list_items(line_store, condition="poor", on=ON)) == 1
    assert (
        len(
            archives.list_items(
                line_store, category="artwork", location_ref="STORE1", on=ON
            )
        )
        == 1
    )


def test_conservation_lifecycle(line_store: Store):
    setup_world(line_store)
    catalogued(
        line_store,
        "Torn poster",
        category="artwork",
        condition="poor",
        valuation_cents=40_000,
    )
    with pytest.raises(ValidationError, match="in the past"):
        archives.plan_treatment(
            line_store,
            ACTOR,
            "ARC0001",
            conservator_ref="CON01",
            title="Paper repair",
            planned_on=date(2024, 5, 1),
            on=ON,
        )
    treatment = archives.plan_treatment(
        line_store,
        ACTOR,
        "ARC0001",
        conservator_ref="CON01",
        title="Paper repair",
        planned_on=date(2024, 6, 10),
        estimated_cents=30_000,
        method="Japanese tissue",
        on=ON,
    )
    assert treatment["code"] == "ACN0001"
    assert treatment["status"] == "planned"
    assert treatment["conservator"] == "CON01"
    with pytest.raises(ConflictError, match="already has treatment"):
        archives.plan_treatment(
            line_store,
            ACTOR,
            "ARC0001",
            conservator_ref="CON02",
            title="Second opinion",
            planned_on=date(2024, 6, 12),
            on=ON,
        )
    # A planned treatment blocks display and loans alike.
    with pytest.raises(ConflictError, match="needs conservation|treatment"):
        archives.set_item_status(line_store, ACTOR, "ARC0001", "on_display", on=ON)
    with pytest.raises(ConflictError, match="needs conservation|treatment"):
        loan_with(line_store, "ARC0001", cover=100_000)
    view = archives.start_treatment(line_store, ACTOR, "ACN0001", on=date(2024, 6, 10))
    assert view["condition_before"] == "poor"
    item = archives.show_item(line_store, "ARC0001", on=ON)
    assert item["status"] == "in_conservation"
    assert item["active_treatment"] == "ACN0001"
    with pytest.raises(ConflictError, match="in_conservation"):
        archives.move_item(
            line_store,
            ACTOR,
            "ARC0001",
            location_ref="VAULT",
            reason="while treated",
            on=ON,
        )
    archives.record_treatment_cost(
        line_store,
        ACTOR,
        "ACN0001",
        kind="materials",
        amount_cents=4_500,
        reference="TISSUE-1",
        on=date(2024, 6, 11),
    )
    view = archives.record_treatment_cost(
        line_store,
        ACTOR,
        "ACN0001",
        kind="labour",
        amount_cents=28_000,
        on=date(2024, 6, 20),
    )
    assert view["spent_cents"] == 32_500
    assert view["variance_cents"] == -2_500
    assert view["over_budget"] is True
    with pytest.raises(ValidationError, match="cost kind"):
        archives.record_treatment_cost(
            line_store, ACTOR, "ACN0001", kind="tea", amount_cents=100, on=ON
        )
    # Conservation may not leave the item worse than it found it.
    with pytest.raises(ValidationError, match="worse than"):
        archives.complete_treatment(
            line_store,
            ACTOR,
            "ACN0001",
            condition_after="fragile",
            on=date(2024, 6, 21),
        )
    view = archives.complete_treatment(
        line_store,
        ACTOR,
        "ACN0001",
        condition_after="good",
        notes="tears stabilised",
        on=date(2024, 6, 21),
    )
    assert view["status"] == "completed"
    item = archives.show_item(line_store, "ARC0001", on=ON)
    assert item["status"] == "catalogued"
    assert item["condition"] == "good"
    assert item["needs_conservation"] is False
    assert item["treatments"][0]["code"] == "ACN0001"
    with pytest.raises(ConflictError, match="costs are closed"):
        archives.record_treatment_cost(
            line_store, ACTOR, "ACN0001", kind="labour", amount_cents=100, on=ON
        )
    shown = archives.show_treatment(line_store, "ACN0001")
    assert [c["kind"] for c in shown["costs"]] == ["materials", "labour"]
    # Now displayable.
    archives.set_item_status(line_store, ACTOR, "ARC0001", "on_display", on=ON)


def test_treatment_gates_and_cancellation(line_store: Store):
    setup_world(line_store)
    catalogued(line_store)
    crew.set_person_status(line_store, ACTOR, "CON02", "suspended")
    with pytest.raises(ConflictError, match="not active"):
        archives.plan_treatment(
            line_store,
            ACTOR,
            "ARC0001",
            conservator_ref="CON02",
            title="Clean",
            planned_on=date(2024, 6, 10),
            on=ON,
        )
    treatment = archives.plan_treatment(
        line_store,
        ACTOR,
        "ARC0001",
        conservator_ref="CON01",
        title="Surface clean",
        planned_on=date(2024, 6, 10),
        on=ON,
    )
    view = archives.assign_conservator(
        line_store, ACTOR, treatment["code"], conservator_ref="CON01", on=ON
    )
    assert view["conservator"] == "CON01"
    archives.start_treatment(line_store, ACTOR, treatment["code"], on=ON)
    with pytest.raises(ConflictError, match="conservator is settled"):
        archives.assign_conservator(
            line_store, ACTOR, treatment["code"], conservator_ref="CON01", on=ON
        )
    view = archives.cancel_treatment(
        line_store, ACTOR, treatment["code"], reason="bench time lost", on=ON
    )
    assert view["status"] == "cancelled"
    # Cancelling mid-treatment returns the item to the catalogue.
    assert archives.show_item(line_store, "ARC0001", on=ON)["status"] == "catalogued"
    with pytest.raises(TransitionError):
        archives.start_treatment(line_store, ACTOR, treatment["code"], on=ON)
    # A displayed item cannot be planned into conservation.
    archives.set_item_status(line_store, ACTOR, "ARC0001", "on_display", on=ON)
    with pytest.raises(ConflictError, match="on_display"):
        archives.plan_treatment(
            line_store,
            ACTOR,
            "ARC0001",
            conservator_ref="CON01",
            title="Clean",
            planned_on=date(2024, 6, 10),
            on=ON,
        )
    assert len(archives.list_treatments(line_store, status="cancelled")) == 1
    assert len(archives.list_treatments(line_store, conservator_ref="CON01")) == 1


def test_loan_creation_and_line_gates(line_store: Store):
    setup_world(line_store)
    catalogued(line_store)
    accession(line_store, "Uncatalogued ledger")
    catalogued(line_store, "Torn poster", category="artwork", condition="poor")
    catalogued(line_store, "Poster on wall", category="artwork")
    archives.set_item_status(line_store, ACTOR, "ARC0004", "on_display", on=ON)
    with pytest.raises(ValidationError, match="end before it starts"):
        archives.create_loan(
            line_store,
            ACTOR,
            borrower_name="Museum",
            starts_on=date(2024, 7, 10),
            ends_on=date(2024, 7, 1),
            on=ON,
        )
    with pytest.raises(ValidationError, match="past period"):
        archives.create_loan(
            line_store,
            ACTOR,
            borrower_name="Museum",
            starts_on=date(2024, 5, 1),
            ends_on=date(2024, 7, 1),
            on=ON,
        )
    billing.add_customer(
        line_store, ACTOR, name="County Museum", kind="organisation", code="MUS01"
    )
    loan = archives.create_loan(
        line_store,
        ACTOR,
        borrower_name="County Museum",
        borrower_customer_ref="MUS01",
        purpose="Steam exhibition",
        starts_on=date(2024, 7, 1),
        ends_on=date(2024, 9, 30),
        insurance_cover_cents=12_500,
        on=ON,
    )
    assert loan["code"] == "ARL0001"
    assert loan["borrower"] == "MUS01"
    assert loan["status"] == "draft"
    with pytest.raises(ConflictError, match="only catalogued"):
        archives.add_loan_line(line_store, ACTOR, "ARL0001", item_ref="ARC0002", on=ON)
    with pytest.raises(ConflictError, match="needs conservation"):
        archives.add_loan_line(line_store, ACTOR, "ARL0001", item_ref="ARC0003", on=ON)
    with pytest.raises(ConflictError, match="on_display"):
        archives.add_loan_line(line_store, ACTOR, "ARL0001", item_ref="ARC0004", on=ON)
    view = archives.add_loan_line(
        line_store, ACTOR, "ARL0001", item_ref="ARC0001", on=ON
    )
    assert view["items"] == 1
    assert view["lines"][0]["code"] == "ALN0001"
    assert view["required_insurance_cents"] == 12_500
    assert view["insurance_ok"] is True
    with pytest.raises(ConflictError, match="already on"):
        archives.add_loan_line(line_store, ACTOR, "ARL0001", item_ref="ARC0001", on=ON)
    # An overlapping second loan cannot reserve the same item...
    other = archives.create_loan(
        line_store,
        ACTOR,
        borrower_name="City Gallery",
        starts_on=date(2024, 9, 1),
        ends_on=date(2024, 12, 1),
        insurance_cover_cents=99_999,
        on=ON,
    )
    with pytest.raises(ConflictError, match="overlapping"):
        archives.add_loan_line(
            line_store, ACTOR, other["code"], item_ref="ARC0001", on=ON
        )
    # ...but a later, non-overlapping one can.
    later = archives.create_loan(
        line_store,
        ACTOR,
        borrower_name="City Gallery",
        starts_on=date(2024, 10, 1),
        ends_on=date(2024, 12, 1),
        insurance_cover_cents=99_999,
        on=ON,
    )
    archives.add_loan_line(line_store, ACTOR, later["code"], item_ref="ARC0001", on=ON)
    # Removing the line from the first loan frees the overlap.
    archives.remove_loan_line(line_store, ACTOR, "ARL0001", item_ref="ARC0001", on=ON)
    with pytest.raises(NotFoundError, match="not on loan"):
        archives.remove_loan_line(
            line_store, ACTOR, "ARL0001", item_ref="ARC0001", on=ON
        )
    archives.remove_loan_line(
        line_store, ACTOR, later["code"], item_ref="ARC0001", on=ON
    )
    archives.add_loan_line(line_store, ACTOR, other["code"], item_ref="ARC0001", on=ON)
    assert (
        len(archives.list_loans(line_store, borrower_customer_ref="MUS01", on=ON)) == 1
    )


def test_loan_insurance_gate_and_dispatch(line_store: Store):
    setup_world(line_store)
    catalogued(line_store)  # valuation $100 -> insurance $125
    catalogued(
        line_store, "Brass lamp", category="object", valuation_cents=20_000
    )  # insurance $250
    loan = archives.create_loan(
        line_store,
        ACTOR,
        borrower_name="County Museum",
        starts_on=date(2024, 7, 1),
        ends_on=date(2024, 9, 30),
        insurance_cover_cents=30_000,
        on=ON,
    )
    with pytest.raises(ConflictError, match="no items"):
        archives.agree_loan(line_store, ACTOR, loan["code"], on=ON)
    archives.add_loan_line(line_store, ACTOR, loan["code"], item_ref="ARC0001", on=ON)
    archives.add_loan_line(line_store, ACTOR, loan["code"], item_ref="ARC0002", on=ON)
    view = archives.show_loan(line_store, loan["code"], on=ON)
    assert view["required_insurance_cents"] == 37_500
    assert view["insurance_shortfall_cents"] == 7_500
    with pytest.raises(ConflictError, match=r"below the \$375\.00"):
        archives.agree_loan(line_store, ACTOR, loan["code"], on=ON)
    archives.set_loan_cover(
        line_store, ACTOR, loan["code"], insurance_cover_cents=37_500, on=ON
    )
    view = archives.agree_loan(line_store, ACTOR, loan["code"], on=ON)
    assert view["status"] == "agreed"
    assert view["required_insurance_cents"] == 37_500
    # Draft-only edits close once agreed.
    with pytest.raises(ConflictError, match="closed"):
        archives.set_loan_cover(
            line_store, ACTOR, loan["code"], insurance_cover_cents=1, on=ON
        )
    with pytest.raises(ConflictError, match="closed"):
        archives.add_loan_line(
            line_store, ACTOR, loan["code"], item_ref="ARC0001", on=ON
        )
    # Dispatch needs every condition check, and not too early.
    with pytest.raises(ConflictError, match="at most 14 days early"):
        archives.dispatch_loan(line_store, ACTOR, loan["code"], on=ON)
    with pytest.raises(ConflictError, match="no condition check"):
        archives.dispatch_loan(line_store, ACTOR, loan["code"], on=date(2024, 6, 25))
    with pytest.raises(ConflictError, match="not fit to travel"):
        archives.check_out_line(
            line_store,
            ACTOR,
            loan["code"],
            item_ref="ARC0001",
            condition_out="poor",
            on=date(2024, 6, 25),
        )
    archives.check_out_line(
        line_store,
        ACTOR,
        loan["code"],
        item_ref="ARC0001",
        condition_out="fair",
        on=date(2024, 6, 25),
    )
    with pytest.raises(ConflictError, match="already checked out"):
        archives.check_out_line(
            line_store,
            ACTOR,
            loan["code"],
            item_ref="ARC0001",
            condition_out="fair",
            on=date(2024, 6, 25),
        )
    with pytest.raises(ConflictError, match="already checked out"):
        archives.cancel_loan(
            line_store, ACTOR, loan["code"], reason="exhibition off", on=ON
        )
    archives.check_out_line(
        line_store,
        ACTOR,
        loan["code"],
        item_ref="ARC0002",
        condition_out="good",
        on=date(2024, 6, 25),
    )
    view = archives.dispatch_loan(line_store, ACTOR, loan["code"], on=date(2024, 6, 25))
    assert view["status"] == "dispatched"
    assert view["unreturned_items"] == 2
    assert archives.show_item(line_store, "ARC0001", on=ON)["status"] == "on_loan"
    # Valuation is frozen while the item is out.
    with pytest.raises(ConflictError, match="valuation is frozen"):
        archives.revalue_item(
            line_store, ACTOR, "ARC0001", valuation_cents=1, reason="while out", on=ON
        )
    # Occupancy still reserves the shelf.
    assert archives.show_location(line_store, "STORE1", on=ON)["occupancy"] == 2
    # Partial return leaves the loan dispatched.
    view = archives.return_line(
        line_store,
        ACTOR,
        loan["code"],
        item_ref="ARC0002",
        condition_in="good",
        on=date(2024, 8, 1),
    )
    assert view["status"] == "dispatched"
    assert view["unreturned_items"] == 1
    assert archives.show_item(line_store, "ARC0002", on=ON)["status"] == "catalogued"
    view = archives.return_line(
        line_store,
        ACTOR,
        loan["code"],
        item_ref="ARC0001",
        condition_in="fair",
        on=date(2024, 9, 15),
    )
    assert view["status"] == "returned"
    assert view["returned_on"] == "2024-09-15"
    assert view["overdue"] is False


def test_loan_overdue_extension_and_damage(line_store: Store):
    setup_world(line_store)
    catalogued(line_store)
    catalogued(line_store, "Second timetable")
    loan_with(line_store)
    # A non-overlapping October reservation is made before dispatch.
    later = loan_with(
        line_store,
        "ARC0001",
        starts_on=date(2024, 10, 1),
        ends_on=date(2024, 11, 30),
        borrower="City Gallery",
    )
    assert later["code"] == "ARL0002"
    archives.agree_loan(line_store, ACTOR, "ARL0001", on=ON)
    archives.check_out_line(
        line_store,
        ACTOR,
        "ARL0001",
        item_ref="ARC0001",
        condition_out="fair",
        on=date(2024, 6, 25),
    )
    view = archives.dispatch_loan(line_store, ACTOR, "ARL0001", on=date(2024, 6, 25))
    assert view["overdue"] is False
    view = archives.show_loan(line_store, "ARL0001", on=date(2024, 10, 5))
    assert view["overdue"] is True
    assert view["days_overdue"] == 5
    assert [
        loan["code"]
        for loan in archives.list_loans(
            line_store, overdue_only=True, on=date(2024, 10, 5)
        )
    ] == ["ARL0001"]
    # Extending into the clashing reservation is refused; a clean
    # extension clears the overdue flag.
    with pytest.raises(ConflictError, match="clash with loan ARL0002"):
        archives.extend_loan(
            line_store,
            ACTOR,
            "ARL0001",
            new_ends_on=date(2024, 10, 15),
            reason="exhibition extended",
            on=date(2024, 9, 20),
        )
    archives.cancel_loan(
        line_store, ACTOR, "ARL0002", reason="gallery withdrew", on=date(2024, 9, 20)
    )
    with pytest.raises(ValidationError, match="must end later"):
        archives.extend_loan(
            line_store,
            ACTOR,
            "ARL0001",
            new_ends_on=date(2024, 9, 30),
            reason="no change",
            on=date(2024, 9, 20),
        )
    view = archives.extend_loan(
        line_store,
        ACTOR,
        "ARL0001",
        new_ends_on=date(2024, 10, 31),
        reason="exhibition extended",
        on=date(2024, 9, 20),
    )
    assert view["ends_on"] == "2024-10-31"
    assert (
        archives.show_loan(line_store, "ARL0001", on=date(2024, 10, 5))["overdue"]
        is False
    )
    # Damage must be flagged, with notes, and show in the condition.
    with pytest.raises(ValidationError, match="flag the damage"):
        archives.return_line(
            line_store,
            ACTOR,
            "ARL0001",
            item_ref="ARC0001",
            condition_in="poor",
            on=date(2024, 10, 20),
        )
    with pytest.raises(ValidationError, match="no worse"):
        archives.return_line(
            line_store,
            ACTOR,
            "ARL0001",
            item_ref="ARC0001",
            condition_in="fair",
            damaged=True,
            damage_notes="scuffed",
            on=date(2024, 10, 20),
        )
    with pytest.raises(ValidationError, match="damage notes"):
        archives.return_line(
            line_store,
            ACTOR,
            "ARL0001",
            item_ref="ARC0001",
            condition_in="poor",
            damaged=True,
            on=date(2024, 10, 20),
        )
    view = archives.return_line(
        line_store,
        ACTOR,
        "ARL0001",
        item_ref="ARC0001",
        condition_in="poor",
        damaged=True,
        damage_notes="torn corner",
        on=date(2024, 10, 20),
    )
    assert view["status"] == "returned"
    assert view["lines"][0]["damaged"] is True
    item = archives.show_item(line_store, "ARC0001", on=ON)
    # Quarantined, with a follow-up assessment already planned.
    assert item["status"] == "withdrawn"
    assert item["condition"] == "poor"
    assert item["active_treatment"] == "ACN0001"
    followup = archives.show_treatment(line_store, "ACN0001")
    assert followup["conservator"] is None
    assert followup["planned_on"] == "2024-11-03"
    with pytest.raises(ConflictError, match="no conservator"):
        archives.start_treatment(line_store, ACTOR, "ACN0001", on=date(2024, 10, 21))
    archives.assign_conservator(
        line_store, ACTOR, "ACN0001", conservator_ref="CON01", on=date(2024, 10, 21)
    )
    archives.start_treatment(line_store, ACTOR, "ACN0001", on=date(2024, 10, 22))
    archives.complete_treatment(
        line_store, ACTOR, "ACN0001", condition_after="fair", on=date(2024, 11, 1)
    )
    item = archives.show_item(line_store, "ARC0001", on=ON)
    assert item["status"] == "catalogued"
    assert item["condition"] == "fair"


def test_digitisation_rules(line_store: Store):
    setup_world(line_store)
    accession(line_store)
    with pytest.raises(ConflictError, match="only catalogued"):
        archives.plan_digitisation(
            line_store,
            ACTOR,
            "ARC0001",
            file_format="tiff",
            planned_on=date(2024, 6, 10),
            resolution_dpi=600,
            on=ON,
        )
    archives.set_item_status(line_store, ACTOR, "ARC0001", "catalogued", on=ON)
    with pytest.raises(ValidationError, match="resolution_dpi"):
        archives.plan_digitisation(
            line_store,
            ACTOR,
            "ARC0001",
            file_format="jpeg",
            planned_on=date(2024, 6, 10),
            on=ON,
        )
    with pytest.raises(ValidationError, match="no resolution_dpi"):
        archives.plan_digitisation(
            line_store,
            ACTOR,
            "ARC0001",
            file_format="wav",
            planned_on=date(2024, 6, 10),
            resolution_dpi=300,
            on=ON,
        )
    with pytest.raises(ValidationError, match="file_format"):
        archives.plan_digitisation(
            line_store,
            ACTOR,
            "ARC0001",
            file_format="png",
            planned_on=date(2024, 6, 10),
            resolution_dpi=300,
            on=ON,
        )
    job = archives.plan_digitisation(
        line_store,
        ACTOR,
        "ARC0001",
        file_format="tiff",
        planned_on=date(2024, 6, 10),
        resolution_dpi=600,
        on=ON,
    )
    assert job["code"] == "ADG0001"
    assert job["rights_status"] == "unknown"
    assert job["publishable"] is False
    with pytest.raises(ConflictError, match="already has tiff job"):
        archives.plan_digitisation(
            line_store,
            ACTOR,
            "ARC0001",
            file_format="tiff",
            planned_on=date(2024, 6, 11),
            resolution_dpi=300,
            on=ON,
        )
    # A different format may run alongside.
    archives.plan_digitisation(
        line_store,
        ACTOR,
        "ARC0001",
        file_format="pdf",
        planned_on=date(2024, 6, 11),
        on=ON,
    )
    with pytest.raises(TransitionError):
        archives.complete_digitisation(
            line_store, ACTOR, "ADG0001", checksum="a" * 64, on=ON
        )
    archives.start_digitisation(line_store, ACTOR, "ADG0001", on=date(2024, 6, 10))
    with pytest.raises(ValidationError, match="checksum"):
        archives.complete_digitisation(
            line_store,
            ACTOR,
            "ADG0001",
            checksum="not-hex",
            on=date(2024, 6, 11),
        )
    view = archives.complete_digitisation(
        line_store,
        ACTOR,
        "ADG0001",
        checksum="A" * 64,
        rights_status="cleared",
        on=date(2024, 6, 11),
    )
    assert view["checksum"] == "a" * 64
    assert view["publishable"] is True
    item = archives.show_item(line_store, "ARC0001", on=ON)
    assert item["digitised"] is True
    assert item["digitisation_jobs_completed"] == 1
    # The same file cannot be digitised twice under another job.
    archives.start_digitisation(line_store, ACTOR, "ADG0002", on=date(2024, 6, 12))
    with pytest.raises(ConflictError, match="same file"):
        archives.complete_digitisation(
            line_store,
            ACTOR,
            "ADG0002",
            checksum="a" * 64,
            on=date(2024, 6, 12),
        )
    view = archives.complete_digitisation(
        line_store,
        ACTOR,
        "ADG0002",
        checksum="b" * 40,
        rights_status="restricted",
        on=date(2024, 6, 12),
    )
    assert view["publishable"] is False
    # Starting is gated on the item still being catalogued.
    catalogued(line_store, "Poster", category="artwork")
    job = archives.plan_digitisation(
        line_store,
        ACTOR,
        "ARC0002",
        file_format="jpeg",
        planned_on=date(2024, 6, 15),
        resolution_dpi=300,
        on=ON,
    )
    archives.set_item_status(line_store, ACTOR, "ARC0002", "on_display", on=ON)
    with pytest.raises(ConflictError, match="only catalogued"):
        archives.start_digitisation(line_store, ACTOR, job["code"], on=ON)
    view = archives.cancel_digitisation(
        line_store, ACTOR, job["code"], reason="on display instead", on=ON
    )
    assert view["status"] == "cancelled"
    assert len(archives.list_digitisation(line_store, status="completed")) == 2
    assert len(archives.list_digitisation(line_store, item_ref="ARC0001")) == 2


def test_deaccession_rules(line_store: Store):
    setup_world(line_store)
    catalogued(line_store)
    catalogued(line_store, "Duplicate print", category="artwork", valuation_cents=5_000)
    # An item out on loan cannot be proposed.
    dispatched(line_store, "ARC0001")
    with pytest.raises(ConflictError, match="on_loan"):
        archives.propose_deaccession(
            line_store,
            "Proposer Pat",
            "ARC0001",
            reason="surplus",
            method="transfer",
            on=ON,
        )
    archives.return_line(
        line_store,
        ACTOR,
        "ARL0001",
        item_ref="ARC0001",
        condition_in="fair",
        on=date(2024, 8, 1),
    )
    proposal = archives.propose_deaccession(
        line_store,
        "Proposer Pat",
        "ARC0002",
        reason="duplicate of ARC0009, poor state",
        method="transfer",
        on=ON,
    )
    assert proposal["code"] == "ADE0001"
    assert proposal["status"] == "proposed"
    with pytest.raises(ConflictError, match="already has deaccession"):
        archives.propose_deaccession(
            line_store,
            "Proposer Pat",
            "ARC0002",
            reason="again",
            method="sale",
            on=ON,
        )
    # A pending proposal freezes the item.
    with pytest.raises(ConflictError, match="pending"):
        archives.move_item(
            line_store, ACTOR, "ARC0002", location_ref="VAULT", reason="tidy", on=ON
        )
    with pytest.raises(ConflictError, match="pending"):
        archives.revalue_item(
            line_store, ACTOR, "ARC0002", valuation_cents=1, reason="tidy", on=ON
        )
    with pytest.raises(ConflictError, match="pending"):
        loan_with(line_store, "ARC0002", cover=99_999)
    # The proposer cannot decide their own proposal.
    with pytest.raises(ConflictError, match="second person"):
        archives.approve_deaccession(line_store, "proposer pat", "ADE0001", on=ON)
    with pytest.raises(ValidationError, match="rejection reason"):
        archives.reject_deaccession(
            line_store, "Approver Ann", "ADE0001", reason=" ", on=ON
        )
    view = archives.reject_deaccession(
        line_store,
        "Approver Ann",
        "ADE0001",
        reason="only copy with the donor inscription",
        on=ON,
    )
    assert view["status"] == "rejected"
    assert archives.show_item(line_store, "ARC0002", on=ON)["status"] == "catalogued"
    with pytest.raises(ConflictError, match="already rejected"):
        archives.approve_deaccession(line_store, "Approver Ann", "ADE0001", on=ON)
    # Re-propose and approve: the item leaves, freeing its shelf.
    occupancy_before = archives.show_location(line_store, "STORE1", on=ON)["occupancy"]
    proposal = archives.propose_deaccession(
        line_store,
        "Proposer Pat",
        "ARC0002",
        reason="donor family asked for its return",
        method="return_to_donor",
        on=ON,
    )
    view = archives.approve_deaccession(
        line_store,
        "Approver Ann",
        proposal["code"],
        reason="agreed at trustees meeting",
        on=ON,
    )
    assert view["status"] == "approved"
    assert view["approver"] == "Approver Ann"
    item = archives.show_item(line_store, "ARC0002", on=ON)
    assert item["status"] == "deaccessioned"
    assert "return_to_donor" in item["status_reason"]
    assert (
        archives.show_location(line_store, "STORE1", on=ON)["occupancy"]
        == occupancy_before - 1
    )
    with pytest.raises(ValidationError, match="method"):
        archives.propose_deaccession(
            line_store,
            "Proposer Pat",
            "ARC0001",
            reason="surplus",
            method="bonfire",
            on=ON,
        )
    assert len(archives.list_deaccessions(line_store, status="approved")) == 1
    assert len(archives.list_deaccessions(line_store, item_ref="ARC0002")) == 2


def test_report_and_due_list(line_store: Store):
    setup_world(line_store)
    catalogued(line_store)  # ARC0001 fair document, $100
    catalogued(
        line_store,
        "Torn poster",
        category="artwork",
        condition="poor",
        valuation_cents=40_000,
    )  # ARC0002
    catalogued(
        line_store,
        "Brass lamp",
        category="object",
        location_ref="VAULT",
        valuation_cents=20_000,
    )  # ARC0003
    accession(
        line_store,
        "Unsorted box",
        category="object",
        location_ref="VAULT",
        provenance="",
        valuation_cents=0,
    )  # ARC0004, VAULT now full
    archives.record_reading(
        line_store,
        ACTOR,
        "STORE1",
        taken_on=date(2024, 6, 2),
        temp_tenths_c=260,
        humidity_pct=48,
        on=date(2024, 6, 2),
    )
    # One item digitised, one loan overdue, one treatment planned.
    job = archives.plan_digitisation(
        line_store,
        ACTOR,
        "ARC0001",
        file_format="tiff",
        planned_on=date(2024, 6, 5),
        resolution_dpi=600,
        rights_status="cleared",
        on=ON,
    )
    archives.start_digitisation(line_store, ACTOR, job["code"], on=date(2024, 6, 5))
    archives.complete_digitisation(
        line_store,
        ACTOR,
        job["code"],
        checksum="c" * 64,
        on=date(2024, 6, 6),
    )
    dispatched(line_store, "ARC0003", condition="fair", cover=25_000)
    archives.plan_treatment(
        line_store,
        ACTOR,
        "ARC0002",
        conservator_ref="CON01",
        title="Paper repair",
        planned_on=date(2024, 10, 10),
        estimated_cents=30_000,
        on=ON,
    )
    archives.propose_deaccession(
        line_store,
        "Proposer Pat",
        "ARC0004",
        reason="unprovenanced duplicate",
        method="destruction",
        on=ON,
    )
    report = archives.report(line_store, on=date(2024, 10, 5))
    assert report["items"] == 4
    assert report["by_status"] == {
        "catalogued": 2,
        "on_loan": 1,
        "accessioned": 1,
    }
    assert report["by_category"] == {"document": 1, "artwork": 1, "object": 2}
    assert report["by_condition"]["poor"] == 1
    assert report["total_valuation_cents"] == 70_000
    assert report["total_insurance_cents"] == 87_500
    assert report["on_loan_items"] == 1
    assert report["overdue_loans"] == [
        {
            "loan": "ARL0001",
            "borrower_name": "County Museum",
            "ends_on": "2024-09-30",
            "days_overdue": 5,
        }
    ]
    assert report["items_needing_conservation"] == ["ARC0002"]
    assert report["digitised_items"] == 1
    assert report["digitisation_eligible"] == 3
    assert report["digitisation_coverage_percent"] == 33.3
    assert report["locations_near_capacity"] == ["VAULT"]
    assert report["recent_excursions"] == []  # June reading is stale by October
    assert report["open_treatments"] == 1
    assert report["pending_deaccessions"] == 1
    assert report["loans_by_status"] == {"dispatched": 1}
    due = archives.due_list(line_store, on=date(2024, 10, 5))
    assert [loan["loan"] for loan in due["overdue_loans"]] == ["ARL0001"]
    # ARC0002 already has a treatment planned, so it is not chased twice.
    assert due["items_needing_conservation"] == []
    assert [t["treatment"] for t in due["treatments_due"]] == ["ACN0001"]
    assert [p["item"] for p in due["pending_deaccessions"]] == ["ARC0004"]
    assert [loc["location"] for loc in due["locations_near_capacity"]] == ["VAULT"]
    assert due["count"] == 4
    # A fresh excursion shows up in both lists.
    archives.record_reading(
        line_store,
        ACTOR,
        "STORE1",
        taken_on=date(2024, 10, 4),
        temp_tenths_c=260,
        humidity_pct=48,
        on=date(2024, 10, 5),
    )
    report = archives.report(line_store, on=date(2024, 10, 5))
    assert len(report["recent_excursions"]) == 1
    due = archives.due_list(line_store, on=date(2024, 10, 5))
    assert len(due["recent_excursions"]) == 1
    assert due["count"] == 5
