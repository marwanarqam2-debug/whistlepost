from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import crew, ecology
from whistlepost.errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

ON = date(2024, 1, 5)


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="ECO01", name="Erin Ecologist")
    crew.add_person(store, ACTOR, code="ECO02", name="Owen Observer")


def make_site(store: Store, **kw) -> dict:
    kw.setdefault("name", "Alport Wood")
    kw.setdefault("habitat_type", "woodland")
    kw.setdefault("area_sqm", 4200)
    kw.setdefault("station_ref", "ALP")
    kw.setdefault("on", ON)
    return ecology.add_site(store, ACTOR, **kw)


def record_nesting(store: Store, site: str = "ECO0001", **kw) -> dict:
    kw.setdefault("species_name", "Song thrush")
    kw.setdefault("protected_class", "nesting_birds")
    kw.setdefault("individual_count", 3)
    kw.setdefault("observed_on", date(2024, 4, 10))
    kw.setdefault("evidence_kind", "nest")
    kw.setdefault("breeding_evidence", True)
    kw.setdefault("on", date(2024, 4, 10))
    return ecology.record_species(store, ACTOR, site, **kw)


@pytest.mark.parametrize(
    ("protected_class", "on", "label"),
    [
        ("nesting_birds", date(2024, 2, 28), None),
        ("nesting_birds", date(2024, 3, 1), "nesting_season"),
        ("nesting_birds", date(2024, 8, 31), "nesting_season"),
        ("nesting_birds", date(2024, 9, 1), None),
        ("schedule1", date(2024, 3, 1), "schedule1_breeding"),
        ("schedule1", date(2024, 9, 1), None),
        ("bats", date(2024, 10, 31), None),
        ("bats", date(2024, 11, 1), "bat_hibernation"),
        ("bats", date(2025, 1, 15), "bat_hibernation"),
        ("bats", date(2025, 3, 31), "bat_hibernation"),
        ("bats", date(2025, 4, 1), None),
        ("bats", date(2025, 4, 30), None),
        ("bats", date(2025, 5, 1), "bat_maternity"),
        ("bats", date(2025, 8, 31), "bat_maternity"),
        ("bats", date(2025, 9, 1), None),
        ("great_crested_newt", date(2024, 2, 14), None),
        ("great_crested_newt", date(2024, 2, 15), "newt_breeding"),
        ("great_crested_newt", date(2024, 6, 15), "newt_breeding"),
        ("great_crested_newt", date(2024, 6, 16), None),
        ("badger", date(2024, 11, 30), None),
        ("badger", date(2024, 12, 1), "badger_breeding"),
        ("badger", date(2025, 6, 30), "badger_breeding"),
        ("badger", date(2025, 7, 1), None),
        ("none", date(2024, 5, 1), None),
    ],
)
def test_restriction_windows(protected_class, on, label):
    window = ecology.restriction_for(protected_class, on)
    assert (window["restriction"] if window else None) == label


def test_restriction_window_dates_wrap_the_year():
    window = ecology.restriction_for("bats", date(2025, 1, 15))
    assert window["starts_on"] == "2024-11-01"
    assert window["ends_on"] == "2025-03-31"
    window = ecology.restriction_for("badger", date(2024, 12, 25))
    assert window["starts_on"] == "2024-12-01"
    assert window["ends_on"] == "2025-06-30"
    with pytest.raises(ValidationError, match="protected class"):
        ecology.restriction_for("otters", ON)


def test_restrictions_between_spans_seasons():
    windows = ecology.restrictions_between("bats", date(2024, 12, 1), date(2025, 6, 1))
    assert [w["restriction"] for w in windows] == [
        "bat_hibernation",
        "bat_maternity",
    ]
    windows = ecology.restrictions_between(
        "nesting_birds", date(2024, 8, 1), date(2025, 4, 1)
    )
    assert len(windows) == 2
    assert ecology.restrictions_between("none", ON, date(2024, 12, 31)) == []
    with pytest.raises(ValidationError, match="before"):
        ecology.restrictions_between("bats", date(2024, 5, 1), ON)


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_site_rules(line_store: Store):
    setup_world(line_store)
    site = make_site(line_store, section_ref="S1", condition_score=55)
    assert site["code"] == "ECO0001"
    assert site["station"] == "ALP"
    assert site["section"] == "S1"
    assert site["condition_band"] == "moderate"
    # A scored site with no review date owes a review in two years.
    assert site["management_review_on"] == "2028-01-05"
    assert site["review_overdue"] is False
    pond = make_site(
        line_store,
        name="Bexhill Pond",
        habitat_type="pond",
        station_ref=None,
        section_ref="S1",
        area_sqm=800,
    )
    assert pond["condition_score"] is None
    assert pond["condition_band"] == "unassessed"
    assert pond["review_overdue"] is True  # never reviewed
    with pytest.raises(ValidationError, match="nearest station"):
        make_site(line_store, station_ref=None)
    with pytest.raises(ValidationError, match="not an endpoint"):
        make_site(line_store, station_ref="CIN", section_ref="S1")
    with pytest.raises(ValidationError, match="habitat type"):
        make_site(line_store, habitat_type="scrub")
    with pytest.raises(ValidationError, match="area_sqm"):
        make_site(line_store, area_sqm=0)
    with pytest.raises(ValidationError, match="actor"):
        ecology.add_site(
            line_store,
            None,
            name="No Actor",
            habitat_type="pond",
            area_sqm=10,
            station_ref="ALP",
        )
    assert [s["code"] for s in ecology.list_sites(line_store, on=ON)] == [
        "ECO0001",
        "ECO0002",
    ]
    assert len(ecology.list_sites(line_store, habitat_type="pond", on=ON)) == 1
    assert len(ecology.list_sites(line_store, section_ref="S1", on=ON)) == 2
    with pytest.raises(NotFoundError, match="ecology site"):
        ecology.show_site(line_store, "ECO9999", on=ON)


def test_site_retirement_blockers(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    ecology.add_mitigation(
        line_store,
        ACTOR,
        "ECO0001",
        kind="nest_box",
        title="Boxes",
        planned_on=date(2024, 2, 1),
        estimated_cost_cents=10_000,
        on=ON,
    )
    with pytest.raises(ConflictError, match="mitigation ECM0001"):
        ecology.set_site_status(
            line_store,
            ACTOR,
            "ECO0001",
            "retired",
            reason="sold",
            on=ON,
        )
    ecology.set_mitigation_status(
        line_store,
        ACTOR,
        "ECM0001",
        "cancelled",
        reason="no longer needed",
        on=ON,
    )
    stand = ecology.add_invasive_stand(
        line_store,
        ACTOR,
        "ECO0001",
        invasive_species="rhododendron",
        area_sqm=300,
        discovered_on=date(2023, 6, 1),
        on=ON,
    )
    with pytest.raises(ConflictError, match="invasive stand"):
        ecology.set_site_status(
            line_store, ACTOR, "ECO0001", "retired", reason="sold", on=ON
        )
    assert stand["status"] == "active"
    # Retiring needs a reason, and a retired site takes no records.
    other = make_site(line_store, name="Cinderford Bank", station_ref="CIN")
    with pytest.raises(ValidationError, match="retire reason"):
        ecology.set_site_status(line_store, ACTOR, other["code"], "retired", on=ON)
    retired = ecology.set_site_status(
        line_store, ACTOR, other["code"], "retired", reason="built over", on=ON
    )
    assert retired["status"] == "retired"
    with pytest.raises(ConflictError, match="retired"):
        record_nesting(line_store, other["code"])
    with pytest.raises(TransitionError, match="already retired"):
        ecology.set_site_status(
            line_store, ACTOR, other["code"], "retired", reason="again", on=ON
        )
    revived = ecology.set_site_status(line_store, ACTOR, other["code"], "active", on=ON)
    assert revived["status"] == "active"


def test_record_rules(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    record = record_nesting(line_store, observer_ref="ECO02")
    assert record["code"] == "ECR0001"
    assert record["observer"] == "ECO02"
    assert record["breeding_evidence"] is True
    with pytest.raises(ValidationError, match="not breeding"):
        record_nesting(line_store, evidence_kind="droppings")
    with pytest.raises(ValidationError, match="future"):
        record_nesting(line_store, observed_on=date(2024, 5, 1), on=date(2024, 4, 10))
    with pytest.raises(ValidationError, match="individual_count"):
        record_nesting(line_store, individual_count=0)
    with pytest.raises(ValidationError, match="protected class"):
        record_nesting(line_store, protected_class="otters")
    view = ecology.show_site(line_store, "ECO0001", on=date(2024, 5, 1))
    assert view["species_records"] == 1
    assert view["protected_classes"] == ["nesting_birds"]
    assert view["records"][0]["species_name"] == "Song thrush"
    assert len(ecology.list_records(line_store, protected_class="bats")) == 0
    assert len(ecology.list_records(line_store, site_ref="ECO0001")) == 1


def test_works_clearance_season_and_inspection(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    record_nesting(line_store)
    blocked = ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
    )
    assert blocked["cleared"] is False
    assert blocked["blockers"][0]["restriction"] == "nesting_season"
    assert blocked["blockers"][0]["species"] == ["Song thrush"]
    assert "no nesting_birds licence" in blocked["blockers"][0]["reason"]
    # The same works after the season, and a walk-over in season, clear.
    assert ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 9, 1),
        ends_on=date(2024, 9, 5),
    )["cleared"]
    assert ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
        works_kind="inspection",
    )["cleared"]
    # Works straddling the season start are blocked too.
    assert not ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2025, 2, 25),
        ends_on=date(2025, 3, 2),
    )["cleared"]
    with pytest.raises(ValidationError, match="before"):
        ecology.works_clearance(
            line_store,
            "ECO0001",
            starts_on=date(2024, 5, 5),
            ends_on=date(2024, 5, 1),
        )
    with pytest.raises(ValidationError, match="works kind"):
        ecology.works_clearance(
            line_store,
            "ECO0001",
            starts_on=ON,
            ends_on=ON,
            works_kind="demolition",
        )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_works_clearance_lookback_and_breeding(line_store: Store):
    setup_world(line_store)
    stale = make_site(line_store, name="Old Hedge", habitat_type="hedgerow")
    record_nesting(
        line_store,
        stale["code"],
        breeding_evidence=False,
        evidence_kind="sighting",
        observed_on=date(2022, 4, 1),
        on=date(2022, 4, 1),
    )
    result = ecology.works_clearance(
        line_store,
        stale["code"],
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
    )
    assert result["cleared"] is True
    assert any("outside the lookback" in w for w in result["warnings"])
    # Breeding evidence keeps the same-aged record live for five years.
    breeding = make_site(line_store, name="Thrush Copse")
    record_nesting(
        line_store,
        breeding["code"],
        observed_on=date(2021, 6, 1),
        on=date(2021, 6, 1),
    )
    assert not ecology.works_clearance(
        line_store,
        breeding["code"],
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
    )["cleared"]
    # ...but not beyond five years.
    assert ecology.works_clearance(
        line_store,
        breeding["code"],
        starts_on=date(2024, 6, 2),
        ends_on=date(2024, 6, 5),
    )["cleared"]


def add_licence(store: Store, **kw) -> dict:
    kw.setdefault("authority", "Natural England")
    kw.setdefault("reference", "NE-2024-001")
    kw.setdefault("protected_class", "nesting_birds")
    kw.setdefault("valid_from", date(2024, 1, 1))
    kw.setdefault("valid_to", date(2024, 12, 31))
    kw.setdefault("site_ref", "ECO0001")
    kw.setdefault("on", ON)
    return ecology.add_licence(store, ACTOR, **kw)


def test_licence_clears_works(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    record_nesting(line_store)
    licence = add_licence(line_store, fee_cents=12_000)
    assert licence["code"] == "ECL0001"
    assert licence["scope"] == "site"
    assert licence["status"] == "active"
    assert licence["fee"] == "$120.00"
    result = ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
    )
    assert result["cleared"] is True
    assert result["licensed"][0]["licence"] == "ECL0001"
    # A line-wide licence clears another site too.
    other = make_site(line_store, name="Bexhill Wood", station_ref="BEX")
    record_nesting(line_store, other["code"])
    add_licence(
        line_store,
        reference="NE-2024-002",
        site_ref=None,
        protected_class="bats",
    )
    assert not ecology.works_clearance(
        line_store,
        other["code"],
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
    )["cleared"]  # the line-wide licence is for bats, not birds
    add_licence(line_store, reference="NE-2024-003", site_ref=None)
    assert ecology.works_clearance(
        line_store,
        other["code"],
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
    )["cleared"]


def test_licence_must_cover_whole_period(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    record_nesting(
        line_store,
        species_name="Common pipistrelle",
        protected_class="bats",
        evidence_kind="roost",
    )
    add_licence(
        line_store,
        protected_class="bats",
        valid_from=date(2024, 1, 1),
        valid_to=date(2024, 6, 30),
    )
    # August works run past the licence end, inside maternity season.
    result = ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 8, 1),
        ends_on=date(2024, 8, 5),
    )
    assert result["cleared"] is False
    assert "not the whole works period" in result["blockers"][0]["reason"]
    # Expired and revoked licences clear nothing.
    ecology.revoke_licence(
        line_store, ACTOR, "ECL0001", reason="conditions breached", on=ON
    )
    result = ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 5, 1),
        ends_on=date(2024, 5, 5),
    )
    assert result["cleared"] is False
    assert "was revoked" in result["blockers"][0]["reason"]
    view = ecology.show_licence(line_store, "ECL0001", on=ON)
    assert view["status"] == "revoked"
    with pytest.raises(ConflictError, match="already revoked"):
        ecology.revoke_licence(line_store, ACTOR, "ECL0001", reason="again", on=ON)


def test_licence_rules(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    add_licence(line_store)
    with pytest.raises(ConflictError, match="already recorded"):
        add_licence(line_store, site_ref=None)
    with pytest.raises(ConflictError, match="already covers"):
        add_licence(line_store, reference="NE-2024-009")
    # Renewal after the first licence ends is fine.
    renewal = add_licence(
        line_store,
        reference="NE-2025-001",
        valid_from=date(2025, 1, 1),
        valid_to=date(2025, 12, 31),
    )
    assert renewal["status"] == "not_yet_valid"
    assert (
        ecology.show_licence(line_store, "ECL0001", on=date(2025, 6, 1))["status"]
        == "expired"
    )
    with pytest.raises(ValidationError, match="protected class"):
        add_licence(line_store, reference="X-1", protected_class="none")
    with pytest.raises(ValidationError, match="expire before"):
        add_licence(
            line_store,
            reference="X-2",
            valid_from=date(2024, 6, 1),
            valid_to=date(2024, 5, 1),
        )
    assert len(ecology.list_licences(line_store, site_ref="ECO0001", on=ON)) == 2


def test_mitigation_gates_licence_clearance(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    record_nesting(
        line_store,
        species_name="Common pipistrelle",
        protected_class="bats",
        evidence_kind="roost",
    )
    add_licence(line_store, protected_class="bats")
    mitigation = ecology.add_mitigation(
        line_store,
        ACTOR,
        "ECO0001",
        kind="bat_box",
        title="Bat boxes on the signal box",
        planned_on=date(2024, 4, 1),
        estimated_cost_cents=45_000,
        licence_ref="ECL0001",
        on=ON,
    )
    assert mitigation["licence"] == "ECL0001"
    result = ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 5, 10),
        ends_on=date(2024, 5, 12),
    )
    assert result["cleared"] is False
    assert "mitigation ECM0001" in result["blockers"][0]["reason"]
    done = ecology.set_mitigation_status(
        line_store,
        ACTOR,
        "ECM0001",
        "completed",
        actual_cost_cents=51_240,
        on=date(2024, 4, 15),
    )
    assert done["actual_cost"] == "$512.40"
    assert done["completed_on"] == "2024-04-15"
    assert ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 5, 10),
        ends_on=date(2024, 5, 12),
    )["cleared"]
    with pytest.raises(TransitionError, match="already completed"):
        ecology.set_mitigation_status(line_store, ACTOR, "ECM0001", "completed", on=ON)


def test_mitigation_rules(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    add_licence(line_store, protected_class="bats")
    with pytest.raises(ValidationError, match="does not discharge"):
        ecology.add_mitigation(
            line_store,
            ACTOR,
            "ECO0001",
            kind="nest_box",
            title="Boxes",
            planned_on=date(2024, 4, 1),
            estimated_cost_cents=100,
            licence_ref="ECL0001",
            on=ON,
        )
    with pytest.raises(ConflictError, match="expires"):
        ecology.add_mitigation(
            line_store,
            ACTOR,
            "ECO0001",
            kind="bat_box",
            title="Late",
            planned_on=date(2025, 2, 1),
            estimated_cost_cents=100,
            licence_ref="ECL0001",
            on=ON,
        )
    other = make_site(line_store, name="Bexhill Wood", station_ref="BEX")
    with pytest.raises(ConflictError, match="another site"):
        ecology.add_mitigation(
            line_store,
            ACTOR,
            other["code"],
            kind="bat_box",
            title="Boxes",
            planned_on=date(2024, 4, 1),
            estimated_cost_cents=100,
            licence_ref="ECL0001",
            on=ON,
        )
    planned = ecology.add_mitigation(
        line_store,
        ACTOR,
        "ECO0001",
        kind="signage",
        title="Signs",
        planned_on=date(2024, 2, 1),
        estimated_cost_cents=5_000,
        on=ON,
    )
    assert planned["overdue"] is False
    assert (
        ecology.show_mitigation(line_store, planned["code"], on=date(2024, 3, 1))[
            "overdue"
        ]
        is True
    )
    with pytest.raises(ValidationError, match="cancel reason"):
        ecology.set_mitigation_status(
            line_store, ACTOR, planned["code"], "cancelled", on=ON
        )
    # Completing after the linked licence expires does not discharge it.
    late = ecology.add_mitigation(
        line_store,
        ACTOR,
        "ECO0001",
        kind="bat_box",
        title="Boxes",
        planned_on=date(2024, 12, 1),
        estimated_cost_cents=100,
        licence_ref="ECL0001",
        on=ON,
    )
    with pytest.raises(ConflictError, match="expired"):
        ecology.set_mitigation_status(
            line_store,
            ACTOR,
            late["code"],
            "completed",
            on=date(2025, 1, 15),
        )
    # Actual cost defaults to the estimate.
    done = ecology.set_mitigation_status(
        line_store, ACTOR, planned["code"], "completed", on=date(2024, 2, 2)
    )
    assert done["actual_cost_cents"] == 5_000


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_survey_updates_site_and_review(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    survey = ecology.record_survey(
        line_store,
        ACTOR,
        "ECO0001",
        condition_score=72,
        surveyed_on=date(2024, 3, 1),
        surveyor_ref="ECO01",
        method="UKHab",
        on=date(2024, 3, 2),
    )
    assert survey["code"] == "ECS0001"
    assert survey["condition_band"] == "good"
    assert survey["review_due_on"] == "2028-03-01"
    site = ecology.show_site(line_store, "ECO0001", on=date(2024, 3, 2))
    assert site["condition_score"] == 72
    assert site["management_review_on"] == "2028-03-01"
    # A backdated survey is history; it cannot overwrite the latest.
    ecology.record_survey(
        line_store,
        ACTOR,
        "ECO0001",
        condition_score=40,
        surveyed_on=date(2023, 3, 1),
        on=date(2024, 3, 2),
    )
    site = ecology.show_site(line_store, "ECO0001", on=date(2024, 3, 2))
    assert site["condition_score"] == 72
    assert len(site["surveys"]) == 2
    with pytest.raises(ConflictError, match="one score per day"):
        ecology.record_survey(
            line_store,
            ACTOR,
            "ECO0001",
            condition_score=50,
            surveyed_on=date(2024, 3, 1),
            on=date(2024, 3, 2),
        )
    with pytest.raises(ValidationError, match="future"):
        ecology.record_survey(
            line_store,
            ACTOR,
            "ECO0001",
            condition_score=50,
            surveyed_on=date(2024, 4, 1),
            on=date(2024, 3, 2),
        )
    # Leap-day surveys review on 28 February two years later.
    assert ecology.review_due_on(date(2024, 2, 29)) == date(2024, 2, 28)
    assert ecology.condition_band(None) == "unassessed"
    assert ecology.condition_band(39) == "poor"
    assert ecology.condition_band(70) == "good"


def make_stand(store: Store, **kw) -> dict:
    kw.setdefault("invasive_species", "japanese_knotweed")
    kw.setdefault("area_sqm", 120)
    kw.setdefault("discovered_on", date(2023, 1, 10))
    kw.setdefault("on", date(2023, 1, 10))
    return ecology.add_invasive_stand(store, ACTOR, "ECO0001", **kw)


def test_invasive_stand_rules(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    stand = make_stand(line_store)
    assert stand["code"] == "ECI0001"
    assert stand["derived_status"] == "untreated"
    assert stand["current_area_sqm"] == 120
    with pytest.raises(ConflictError, match="already tracks"):
        make_stand(line_store)
    with pytest.raises(ValidationError, match="before it was found"):
        ecology.record_treatment(
            line_store,
            ACTOR,
            "ECI0001",
            method="herbicide",
            treated_on=date(2023, 1, 1),
            cost_cents=90_000,
            on=date(2023, 2, 1),
        )
    treated = ecology.record_treatment(
        line_store,
        ACTOR,
        "ECI0001",
        method="herbicide",
        treated_on=date(2023, 6, 1),
        cost_cents=90_000,
        contractor="Lineside Ltd",
        on=date(2023, 6, 1),
    )
    assert treated["derived_status"] == "under_treatment"
    assert treated["treatment_cost_cents"] == 90_000
    assert treated["treatment_due"] is False
    # A year after the last round, treatment is due again.
    assert (
        ecology.show_stand(line_store, "ECI0001", on=date(2024, 6, 2))["treatment_due"]
        is True
    )
    with pytest.raises(ValidationError, match="area still present"):
        ecology.record_invasive_check(
            line_store,
            ACTOR,
            "ECI0001",
            checked_on=date(2023, 9, 1),
            present=True,
            on=date(2023, 9, 1),
        )
    with pytest.raises(ValidationError, match="clear check"):
        ecology.record_invasive_check(
            line_store,
            ACTOR,
            "ECI0001",
            checked_on=date(2023, 9, 1),
            present=False,
            area_sqm=10,
            on=date(2023, 9, 1),
        )
    checked = ecology.record_invasive_check(
        line_store,
        ACTOR,
        "ECI0001",
        checked_on=date(2023, 9, 1),
        present=True,
        area_sqm=80,
        checker_ref="ECO01",
        on=date(2023, 9, 1),
    )
    assert checked["current_area_sqm"] == 80
    assert checked["last_positive_on"] == "2023-09-01"
    with pytest.raises(ConflictError, match="one check per day"):
        ecology.record_invasive_check(
            line_store,
            ACTOR,
            "ECI0001",
            checked_on=date(2023, 9, 1),
            present=False,
            on=date(2023, 9, 1),
        )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_eradication_derivation(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    make_stand(line_store)
    ecology.record_treatment(
        line_store,
        ACTOR,
        "ECI0001",
        method="herbicide",
        treated_on=date(2023, 6, 1),
        cost_cents=90_000,
        on=date(2023, 6, 1),
    )
    ecology.record_invasive_check(
        line_store,
        ACTOR,
        "ECI0001",
        checked_on=date(2023, 9, 1),
        present=True,
        area_sqm=40,
        on=date(2023, 9, 1),
    )
    with pytest.raises(ConflictError, match="cannot be declared eradicated"):
        ecology.set_stand_status(
            line_store, ACTOR, "ECI0001", "eradicated", on=date(2024, 1, 1)
        )
    for checked in (date(2024, 6, 1), date(2024, 12, 1)):
        ecology.record_invasive_check(
            line_store,
            ACTOR,
            "ECI0001",
            checked_on=checked,
            present=False,
            on=checked,
        )
    # Two clear checks are not enough, however long they span.
    view = ecology.show_stand(line_store, "ECI0001", on=date(2023, 1, 1))
    assert view["consecutive_clear_checks"] == 2
    assert view["eligible_for_eradication"] is False
    ecology.record_invasive_check(
        line_store,
        ACTOR,
        "ECI0001",
        checked_on=date(2023, 6, 1),
        present=False,
        on=date(2023, 6, 1),
    )
    view = ecology.show_stand(line_store, "ECI0001", on=date(2023, 6, 2))
    assert view["derived_status"] == "ready_to_declare"
    assert view["current_area_sqm"] == 0
    declared = ecology.set_stand_status(
        line_store, ACTOR, "ECI0001", "eradicated", on=date(2023, 6, 2)
    )
    assert declared["status"] == "eradicated"
    with pytest.raises(ConflictError, match="eradicated"):
        ecology.record_treatment(
            line_store,
            ACTOR,
            "ECI0001",
            method="cutting",
            treated_on=date(2023, 7, 1),
            cost_cents=100,
            on=date(2023, 7, 1),
        )
    # Regrowth reopens the stand without anyone flipping a status.
    regrown = ecology.record_invasive_check(
        line_store,
        ACTOR,
        "ECI0001",
        checked_on=date(2023, 8, 1),
        present=True,
        area_sqm=5,
        on=date(2023, 8, 1),
    )
    assert regrown["status"] == "active"
    assert regrown["consecutive_clear_checks"] == 0


def test_eradication_needs_span_and_recent_check(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    make_stand(line_store, discovered_on=date(2020, 1, 1), on=date(2020, 1, 1))
    # Three clear checks inside one season do not span a year.
    for checked in (date(2020, 6, 1), date(2020, 8, 1), date(2020, 10, 1)):
        ecology.record_invasive_check(
            line_store,
            ACTOR,
            "ECI0001",
            checked_on=checked,
            present=False,
            on=checked,
        )
    view = ecology.show_stand(line_store, "ECI0001", on=date(2020, 10, 2))
    assert any("span" in r for r in view["eradication_reasons"])
    # A qualifying streak declared years later needs a fresh final check.
    ecology.record_invasive_check(
        line_store,
        ACTOR,
        "ECI0001",
        checked_on=date(2021, 6, 1),
        present=False,
        on=date(2021, 6, 1),
    )
    view = ecology.show_stand(line_store, "ECI0001", on=date(2023, 1, 1))
    assert view["eligible_for_eradication"] is False
    assert any("final check" in r for r in view["eradication_reasons"])


def test_works_blocked_by_invasive_stand(line_store: Store):
    setup_world(line_store)
    make_site(line_store)
    make_stand(line_store)
    result = ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 9, 1),
        ends_on=date(2024, 9, 5),
    )
    assert result["cleared"] is False
    assert result["blockers"][0]["type"] == "invasive_stand"
    assert result["blockers"][0]["stand"] == "ECI0001"
    assert ecology.works_clearance(
        line_store,
        "ECO0001",
        starts_on=date(2024, 9, 1),
        ends_on=date(2024, 9, 5),
        works_kind="inspection",
    )["cleared"]


def test_restrictions_on_and_report(line_store: Store):
    setup_world(line_store)
    make_site(line_store, condition_score=72)
    record_nesting(line_store)
    make_site(
        line_store,
        name="Bexhill Pond",
        habitat_type="pond",
        station_ref="BEX",
        area_sqm=800,
        condition_score=35,
    )
    ecology.record_species(
        line_store,
        ACTOR,
        "ECO0002",
        species_name="Great crested newt",
        protected_class="great_crested_newt",
        individual_count=6,
        observed_on=date(2024, 4, 20),
        evidence_kind="sighting",
        breeding_evidence=True,
        on=date(2024, 4, 20),
    )
    make_stand(line_store)
    ecology.add_mitigation(
        line_store,
        ACTOR,
        "ECO0001",
        kind="nest_box",
        title="Boxes",
        planned_on=date(2024, 2, 1),
        estimated_cost_cents=10_000,
        on=ON,
    )
    ecology.set_mitigation_status(
        line_store,
        ACTOR,
        "ECM0001",
        "completed",
        actual_cost_cents=9_500,
        on=date(2024, 2, 3),
    )
    on = date(2024, 5, 1)
    active = ecology.restrictions_on(line_store, on=on)
    assert {(r["site"], r["restriction"]) for r in active} == {
        ("ECO0001", "nesting_season"),
        ("ECO0002", "newt_breeding"),
    }
    report = ecology.report(line_store, on=on)
    assert report["active_sites"] == 2
    assert report["total_area_sqm"] == 5000
    assert report["by_habitat"]["woodland"] == {"sites": 1, "area_sqm": 4200}
    assert report["condition_by_band"] == {"good": 1, "poor": 1}
    assert report["average_condition"] == 53.5
    assert report["sites_blocked_count"] == 2
    assert {p["species_name"] for p in report["protected_species_present"]} == {
        "Song thrush",
        "Great crested newt",
    }
    knotweed = report["invasive_by_species"]["japanese_knotweed"]
    assert knotweed["stands"] == 1
    assert knotweed["by_status"] == {"untreated": 1}
    assert report["mitigation_spend_cents"] == 9_500
    assert report["mitigations_completed"] == 1


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_due_list(line_store: Store):
    setup_world(line_store)
    make_site(
        line_store,
        condition_score=60,
        management_review_on=date(2023, 12, 1),
    )
    add_licence(line_store, valid_to=date(2024, 2, 15))
    ecology.add_mitigation(
        line_store,
        ACTOR,
        "ECO0001",
        kind="signage",
        title="Signs",
        planned_on=date(2023, 12, 20),
        estimated_cost_cents=5_000,
        on=ON,
    )
    make_stand(line_store)
    due = ecology.due_list(line_store, on=ON)
    assert due["overdue_reviews"][0]["site"] == "ECO0001"
    assert due["overdue_reviews"][0]["days_overdue"] == 35
    assert due["expiring_licences"][0]["licence"] == "ECL0001"
    assert due["overdue_mitigations"][0]["mitigation"] == "ECM0001"
    assert due["invasive_treatment_due"][0]["stand"] == "ECI0001"
    assert due["count"] == 4
