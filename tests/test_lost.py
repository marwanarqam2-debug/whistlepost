from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import plan_train
from test_trains import ON, ready_passenger

from whistlepost import billing, lost
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

FOUND = ON  # 2024-06-06


def log(store: Store, **kw: object) -> dict:
    args: dict = {
        "category": "umbrella",
        "description": "striped umbrella with wooden handle",
        "found_by": "Guard Price",
        "storage_station_ref": "ALP",
        "found_on": FOUND,
    }
    args.update(kw)
    return lost.log_item(store, ACTOR, **args)  # type: ignore[arg-type]


def test_log_retention_and_where_rules(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store)
    umbrella = log(line_store)
    assert umbrella["code"] == "LOST0001"
    assert umbrella["retention_days"] == 60
    assert umbrella["dispose_after"] == (FOUND + timedelta(days=60)).isoformat()
    assert umbrella["disposal_due"] is False
    phone = log(
        line_store,
        category="electronics",
        description="phone in cracked case",
        found_where="carriage",
        vehicle_ref="SET-A-1",
        service_ref="2A01",
        service_on=FOUND,
        storage_station_ref="CIN",
    )
    assert phone["valuable"] is True
    assert phone["retention_days"] == 180
    assert phone["vehicle"] == "SET-A-1" and phone["service"] == "2A01"
    sandwich = log(line_store, category="perishable", description="cheese sandwich")
    assert sandwich["retention_days"] == 2  # perishables fast-track
    with pytest.raises(ValidationError, match="needs the service"):
        log(line_store, found_where="service")
    with pytest.raises(ValidationError, match="needs the vehicle"):
        log(line_store, found_where="carriage")
    with pytest.raises(ValidationError, match="takes no service"):
        log(line_store, service_ref="2A01", service_on=FOUND)
    with pytest.raises(ValidationError, match="after the item was found"):
        log(
            line_store,
            found_where="service",
            service_ref="2A01",
            service_on=FOUND,
            found_on=FOUND - timedelta(days=1),
        )
    assert len(lost.list_items(line_store, status="stored")) == 3
    assert len(lost.list_items(line_store, category="electronics")) == 1
    assert len(lost.list_items(line_store, storage_station_ref="CIN")) == 1
    # Transfer to the lost-property office; claimed items cannot move.
    moved = lost.transfer_item(line_store, ACTOR, umbrella["code"], "CIN", on=FOUND)
    assert moved["storage_station"] == "CIN"
    with pytest.raises(ConflictError, match="already at"):
        lost.transfer_item(line_store, ACTOR, umbrella["code"], "CIN", on=FOUND)


def test_enquiry_matching_scores(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store)
    on_train = log(
        line_store,
        category="bag",
        description="canvas satchel with brass buckles",
        found_where="service",
        service_ref="2A01",
        service_on=FOUND,
        storage_station_ref="CIN",
    )
    at_station = log(
        line_store,
        category="bag",
        description="leather handbag",
        found_on=FOUND + timedelta(days=20),
    )
    log(  # found before the loss: never the same item
        line_store,
        category="bag",
        description="canvas satchel brass",
        found_on=FOUND - timedelta(days=3),
    )
    enquiry = lost.log_enquiry(
        line_store,
        ACTOR,
        enquirer_name="Pat Passenger",
        category="bag",
        description="canvas satchel, brass buckles",
        lost_on=FOUND,
        service_ref="2A01",
        service_on=FOUND,
        station_ref="BEX",
    )
    assert enquiry["code"] == "ENQ0001"
    result = lost.matches(line_store, enquiry["code"])
    codes = [s["code"] for s in result["suggestions"]]
    assert codes[0] == on_train["code"]
    assert at_station["code"] in codes
    top = result["suggestions"][0]
    # category 40 + same service 30 + same day 20 + shared words capped.
    assert top["score"] == 40 + 30 + 20 + 20
    assert "same service" in " ".join(top["reasons"])
    assert result["suggestion_count"] == 2
    # A station-only enquiry scores storage/route proximity instead.
    station_enquiry = lost.log_enquiry(
        line_store,
        ACTOR,
        enquirer_name="Sue Station",
        category="bag",
        description="handbag",
        lost_on=FOUND + timedelta(days=19),
        station_ref="ALP",
    )
    ranked = lost.matches(line_store, station_enquiry["code"])["suggestions"]
    assert ranked[0]["code"] == at_station["code"]  # stored at ALP, next day
    with pytest.raises(ValidationError, match="not on the day it was lost"):
        lost.log_enquiry(
            line_store,
            ACTOR,
            enquirer_name="Wrong Day",
            category="bag",
            description="satchel",
            lost_on=FOUND + timedelta(days=1),
            service_ref="2A01",
            service_on=FOUND,
        )
    closed = lost.close_enquiry(
        line_store, ACTOR, station_enquiry["code"], reason="found at home"
    )
    assert closed["status"] == "closed"
    with pytest.raises(ConflictError):
        lost.close_enquiry(line_store, ACTOR, station_enquiry["code"])
    assert len(lost.list_enquiries(line_store, status="open")) == 1


def test_claim_with_id_check_and_enquiry(line_store: Store) -> None:
    item = log(line_store)
    customer = billing.add_customer(line_store, ACTOR, name="Uma Umbrella")
    enquiry = lost.log_enquiry(
        line_store,
        ACTOR,
        enquirer_name="Uma Umbrella",
        category="umbrella",
        description="striped umbrella",
        lost_on=FOUND,
        customer_ref=customer["code"],
    )
    with pytest.raises(ValidationError, match="id type"):
        lost.claim_item(
            line_store,
            ACTOR,
            item["code"],
            claimant_name="Uma",
            id_type="library_card",
            claimed_on=FOUND,
        )
    with pytest.raises(ValidationError, match="before then"):
        lost.claim_item(
            line_store,
            ACTOR,
            item["code"],
            claimant_name="Uma",
            id_type="passport",
            claimed_on=FOUND - timedelta(days=1),
        )
    wrong = lost.log_enquiry(
        line_store,
        ACTOR,
        enquirer_name="Hat Person",
        category="clothing",
        description="flat cap",
        lost_on=FOUND,
    )
    with pytest.raises(FitnessError, match="is about a clothing"):
        lost.claim_item(
            line_store,
            ACTOR,
            item["code"],
            claimant_name="Hat",
            id_type="passport",
            claimed_on=FOUND,
            enquiry_ref=wrong["code"],
        )
    claimed = lost.claim_item(
        line_store,
        ACTOR,
        item["code"],
        claimant_name="Uma Umbrella",
        id_type="railcard",
        claimed_on=FOUND + timedelta(days=4),
        enquiry_ref=enquiry["code"],
    )
    assert claimed["status"] == "claimed"
    assert claimed["claimed_by"] == "Uma Umbrella"
    assert claimed["customer"] == customer["code"]  # inherited from enquiry
    assert claimed["days_to_claim"] == 4
    enquiries = {e["code"]: e for e in lost.list_enquiries(line_store)}
    assert enquiries[enquiry["code"]]["status"] == "matched"
    assert enquiries[enquiry["code"]]["matched_item"] == item["code"]
    with pytest.raises(ConflictError, match="claimed"):
        lost.claim_item(
            line_store,
            ACTOR,
            item["code"],
            claimant_name="Again",
            id_type="passport",
            claimed_on=FOUND,
        )
    with pytest.raises(ConflictError, match="claimed"):
        lost.transfer_item(line_store, ACTOR, item["code"], "BEX", on=FOUND)


def test_disposal_rules_by_category(line_store: Store) -> None:
    umbrella = log(line_store)
    # Retention has not run: no disposal yet.
    with pytest.raises(FitnessError, match="retention runs to"):
        lost.dispose_item(
            line_store, ACTOR, umbrella["code"], method="charity", on=FOUND
        )
    due_on = FOUND + timedelta(days=60)
    assert lost.disposal_due(line_store, on=due_on)["due_count"] == 1
    # Return to finder needs a contact; charity is fine for an umbrella.
    with pytest.raises(FitnessError, match="no finder contact"):
        lost.dispose_item(
            line_store,
            ACTOR,
            umbrella["code"],
            method="returned_to_finder",
            on=due_on,
        )
    with pytest.raises(FitnessError, match="only an auction"):
        lost.dispose_item(
            line_store,
            ACTOR,
            umbrella["code"],
            method="charity",
            on=due_on,
            proceeds_cents=100,
        )
    gone = lost.dispose_item(
        line_store, ACTOR, umbrella["code"], method="charity", on=due_on
    )
    assert gone["status"] == "disposed" and gone["disposal_method"] == "charity"
    # Documents: destroyed only, after the long retention.
    passport = log(line_store, category="documents", description="passport in wallet")
    later = FOUND + timedelta(days=180)
    with pytest.raises(FitnessError, match="documents are destroyed"):
        lost.dispose_item(
            line_store,
            ACTOR,
            passport["code"],
            method="auction",
            on=later,
            proceeds_cents=500,
        )
    lost.dispose_item(line_store, ACTOR, passport["code"], method="destroyed", on=later)
    # Valuables: auction with proceeds, not charity.
    ring = log(
        line_store,
        category="jewellery",
        description="gold ring",
        finder_contact="finder@example.com",
    )
    much_later = FOUND + timedelta(days=270)
    with pytest.raises(FitnessError, match="not given to charity"):
        lost.dispose_item(
            line_store, ACTOR, ring["code"], method="charity", on=much_later
        )
    sold = lost.dispose_item(
        line_store,
        ACTOR,
        ring["code"],
        method="auction",
        on=much_later,
        proceeds_cents=7500,
    )
    assert sold["disposal_proceeds_cents"] == 7500
    # Perishable: destroyed after two days.
    sandwich = log(line_store, category="perishable", description="sandwich")
    with pytest.raises(FitnessError, match="perishables are destroyed"):
        lost.dispose_item(
            line_store,
            ACTOR,
            sandwich["code"],
            method="charity",
            on=FOUND + timedelta(days=2),
        )
    lost.dispose_item(
        line_store,
        ACTOR,
        sandwich["code"],
        method="destroyed",
        on=FOUND + timedelta(days=2),
    )
    # Finder with a contact can have an unclaimed item back.
    scarf = log(
        line_store,
        category="clothing",
        description="wool scarf",
        finder_contact="finder@example.com",
    )
    returned = lost.dispose_item(
        line_store,
        ACTOR,
        scarf["code"],
        method="returned_to_finder",
        on=FOUND + timedelta(days=90),
    )
    assert returned["disposal_method"] == "returned_to_finder"


def test_report(line_store: Store) -> None:
    umbrella = log(line_store)
    log(line_store, category="perishable", description="sandwich")
    ring = log(line_store, category="jewellery", description="gold ring")
    lost.claim_item(
        line_store,
        ACTOR,
        umbrella["code"],
        claimant_name="Uma",
        id_type="passport",
        claimed_on=FOUND + timedelta(days=6),
    )
    lost.dispose_item(
        line_store,
        ACTOR,
        ring["code"],
        method="auction",
        on=FOUND + timedelta(days=270),
        proceeds_cents=7500,
    )
    lost.log_enquiry(
        line_store,
        ACTOR,
        enquirer_name="Uma",
        category="umbrella",
        description="striped umbrella",
        lost_on=FOUND,
    )
    report = lost.lost_report(
        line_store, from_date=FOUND, to_date=FOUND + timedelta(days=30)
    )
    assert report["found"] == 3
    assert report["claimed"] == 1
    assert report["claimed_rate_percent"] == 33.3
    assert report["disposed"] == 1
    assert report["still_stored"] == 1
    assert report["average_days_to_claim"] == 6.0
    assert report["auction_proceeds_cents"] == 7500
    assert report["enquiries"] == 1
    assert report["overdue_disposal"] == 1  # the perishable, past 2 days
    categories = {c["category"] for c in report["by_category"]}
    assert categories == {"umbrella", "perishable", "jewellery"}
    assert report["by_disposal_method"] == [{"method": "auction", "items": 1}]
    with pytest.raises(ValidationError):
        lost.lost_report(line_store, from_date=FOUND, to_date=FOUND - timedelta(days=1))
    empty = lost.lost_report(
        line_store,
        from_date=date(2030, 1, 1),
        to_date=date(2030, 1, 31),
    )
    assert empty["found"] == 0 and empty["claimed_rate_percent"] == 0.0
