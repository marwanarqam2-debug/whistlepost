from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import bothy, crew, shifts
from whistlepost.errors import ConflictError, TransitionError, ValidationError
from whistlepost.store import Store

APR10 = date(2026, 4, 10)
APR11 = date(2026, 4, 11)
APR12 = date(2026, 4, 12)
APR13 = date(2026, 4, 13)


def make_bothy(store: Store, *, max_occupants: int = 2, deposit: int = 2000) -> None:
    """One room at Alport, three beds, four volunteers.

    The fire limit (2) sits under the bed count (3) on purpose.
    """
    bothy.add_room(
        store,
        ACTOR,
        code="ALP-BTH",
        name="Bunk room over the booking office",
        station_ref="ALP",
        max_occupants=max_occupants,
        deposit_cents=deposit,
    )
    bothy.add_bed(store, ACTOR, "ALP-BTH", label="B1", kind="bunk_lower")
    bothy.add_bed(store, ACTOR, "ALP-BTH", label="B2", kind="bunk_upper")
    bothy.add_bed(store, ACTOR, "ALP-BTH", label="B3", kind="single")
    for code in ("V1", "V2", "V3", "V4"):
        crew.add_person(store, ACTOR, code=code, name=f"Volunteer {code}")


def book(
    store: Store, bed: str, person: str, start: date, end: date, **kw: object
) -> dict:
    return bothy.book(
        store,
        ACTOR,
        bed_ref=bed,
        person_ref=person,
        check_in_on=start,
        check_out_on=end,
        **kw,  # type: ignore[arg-type]
    )


def test_room_and_bed_register(line_store: Store) -> None:
    with pytest.raises(ValidationError):  # mutations name their actor
        bothy.add_room(line_store, None, code="ALP-BTH", name="Bunks", max_occupants=2)
    make_bothy(line_store)
    view = bothy.show_room(line_store, "ALP-BTH")
    assert view["station"] == "ALP"
    assert view["beds"] == 3 and view["beds_in_service"] == 3
    assert view["deposit"] == "$20.00"
    assert view["needs_cleaning"] is False
    with pytest.raises(ConflictError):  # room codes are recorded once
        bothy.add_room(line_store, ACTOR, code="ALP-BTH", name="Again", max_occupants=1)
    with pytest.raises(ConflictError):  # bed labels too, case aside
        bothy.add_bed(line_store, ACTOR, "ALP-BTH", label="b1", kind="single")
    assert [b["ref"] for b in bothy.list_beds(line_store, room_ref="ALP-BTH")] == [
        "ALP-BTH/B1",
        "ALP-BTH/B2",
        "ALP-BTH/B3",
    ]


def test_no_double_booked_bed_or_person(line_store: Store) -> None:
    make_bothy(line_store)
    first = book(line_store, "ALP-BTH/B1", "V1", APR10, APR12)
    assert first["deposit_cents"] == 2000  # copied from the room
    assert first["nights"] == 2
    with pytest.raises(ConflictError):  # same bed, overlapping nights
        book(line_store, "ALP-BTH/B1", "V2", APR11, APR13)
    with pytest.raises(ConflictError):  # same person, another bed
        book(line_store, "ALP-BTH/B2", "V1", APR11, APR12)
    # The checkout morning frees the bed for that night.
    book(line_store, "ALP-BTH/B1", "V2", APR12, APR13)
    with pytest.raises(ValidationError):  # check-out after check-in
        book(line_store, "ALP-BTH/B2", "V3", APR12, APR12)
    with pytest.raises(ValidationError):  # a stay, not a tenancy
        book(line_store, "ALP-BTH/B2", "V3", APR10, date(2026, 4, 25))


def test_fire_limit_beats_bed_count(line_store: Store) -> None:
    make_bothy(line_store)  # three beds, fire limit two
    book(line_store, "ALP-BTH/B1", "V1", APR10, APR12)
    book(line_store, "ALP-BTH/B2", "V2", APR10, APR12)
    with pytest.raises(ConflictError, match="fire limit"):
        book(line_store, "ALP-BTH/B3", "V3", APR11, APR13)
    book(line_store, "ALP-BTH/B3", "V3", APR12, APR13)  # a quieter night is fine


def test_closed_room_and_broken_bed_take_no_bookings(line_store: Store) -> None:
    make_bothy(line_store)
    bothy.set_bed_status(line_store, ACTOR, "ALP-BTH/B3", status="out_of_service")
    with pytest.raises(ConflictError):
        book(line_store, "ALP-BTH/B3", "V1", APR10, APR11)
    bothy.set_room_status(line_store, ACTOR, "ALP-BTH", status="closed")
    with pytest.raises(ConflictError):
        book(line_store, "ALP-BTH/B1", "V1", APR10, APR11)
    bothy.set_room_status(line_store, ACTOR, "ALP-BTH", status="open")
    book(line_store, "ALP-BTH/B1", "V1", APR10, APR11)


def test_deposit_before_key_and_refund_less_deduction(line_store: Store) -> None:
    make_bothy(line_store)
    stay = book(line_store, "ALP-BTH/B1", "V1", APR10, APR12)
    with pytest.raises(ConflictError, match="no deposit, no key"):
        bothy.check_in(line_store, ACTOR, stay["code"], on=APR10)
    bothy.record_deposit(line_store, ACTOR, stay["code"], on=date(2026, 4, 8))
    with pytest.raises(ConflictError):  # the deposit is paid once
        bothy.record_deposit(line_store, ACTOR, stay["code"], on=APR10)
    view = bothy.check_in(line_store, ACTOR, stay["code"], on=APR10)
    assert view["key_issued_on"] == "2026-04-10"
    with pytest.raises(ConflictError, match="key has not come back"):
        bothy.check_out(line_store, ACTOR, stay["code"], key_returned=False, on=APR12)
    with pytest.raises(ValidationError):  # a deduction says why
        bothy.check_out(
            line_store,
            ACTOR,
            stay["code"],
            key_returned=True,
            deduction_cents=500,
            on=APR12,
        )
    with pytest.raises(ValidationError):  # and never exceeds the deposit
        bothy.check_out(
            line_store,
            ACTOR,
            stay["code"],
            key_returned=True,
            deduction_cents=2500,
            deduction_reason="lost key",
            on=APR12,
        )
    view = bothy.check_out(
        line_store,
        ACTOR,
        stay["code"],
        key_returned=True,
        deduction_cents=500,
        deduction_reason="broken mug",
        on=APR12,
    )
    assert view["status"] == "checked_out"
    assert view["refund_cents"] == 1500
    assert view["deposit_refunded_on"] == "2026-04-12"


def test_zero_deposit_room_needs_no_payment(line_store: Store) -> None:
    make_bothy(line_store)
    bothy.add_room(
        line_store,
        ACTOR,
        code="CIN-BTH",
        name="Van body",
        station_ref="CIN",
        max_occupants=1,
    )
    bothy.add_bed(line_store, ACTOR, "CIN-BTH", label="S1", kind="sofa_bed")
    stay = book(line_store, "CIN-BTH/S1", "V2", APR10, APR11)
    assert stay["deposit_cents"] == 0
    with pytest.raises(ConflictError):  # nothing to pay
        bothy.record_deposit(line_store, ACTOR, stay["code"], on=APR10)
    assert bothy.check_in(line_store, ACTOR, stay["code"], on=APR10)["status"] == (
        "checked_in"
    )


def test_dirty_room_blocks_check_in_until_cleaned(line_store: Store) -> None:
    make_bothy(line_store)
    first = book(line_store, "ALP-BTH/B1", "V1", APR10, APR12)
    bothy.record_deposit(line_store, ACTOR, first["code"], on=APR10)
    bothy.check_in(line_store, ACTOR, first["code"], on=APR10)
    bothy.check_out(line_store, ACTOR, first["code"], key_returned=True, on=APR12)
    assert bothy.show_room(line_store, "ALP-BTH")["needs_cleaning"] is True
    # A cleaning dated before that checkout does not clear it.
    bothy.record_cleaning(line_store, ACTOR, "ALP-BTH", cleaner="Warden", on=APR11)
    assert bothy.show_room(line_store, "ALP-BTH")["needs_cleaning"] is True
    second = book(line_store, "ALP-BTH/B1", "V2", APR12, APR13)
    bothy.record_deposit(line_store, ACTOR, second["code"], on=APR12)
    with pytest.raises(ConflictError, match="ALP-BTH"):
        bothy.check_in(line_store, ACTOR, second["code"], on=APR12)
    view = bothy.record_cleaning(
        line_store, ACTOR, "ALP-BTH", cleaner="Warden", on=APR12
    )
    assert view["needs_cleaning"] is False
    assert bothy.check_in(line_store, ACTOR, second["code"], on=APR12)["status"] == (
        "checked_in"
    )


def test_cancel_and_no_show_free_the_bed(line_store: Store) -> None:
    make_bothy(line_store)
    stay = book(line_store, "ALP-BTH/B1", "V1", APR10, APR12)
    bothy.record_deposit(line_store, ACTOR, stay["code"], on=date(2026, 4, 8))
    view = bothy.cancel_booking(line_store, ACTOR, stay["code"], on=date(2026, 4, 9))
    assert view["refund_cents"] == 2000  # a cancelled deposit comes back whole
    book(line_store, "ALP-BTH/B1", "V1", APR10, APR12)  # bed and person free again
    ghost = book(line_store, "ALP-BTH/B2", "V2", APR10, APR11)
    with pytest.raises(ConflictError):  # not a no-show before the day
        bothy.mark_no_show(line_store, ACTOR, ghost["code"], on=date(2026, 4, 9))
    bothy.mark_no_show(line_store, ACTOR, ghost["code"], on=APR10)
    with pytest.raises(TransitionError):  # a no-show is not then cancelled
        bothy.cancel_booking(line_store, ACTOR, ghost["code"], on=APR10)
    book(line_store, "ALP-BTH/B2", "V3", APR10, APR11)  # the bed is free


def test_booking_tied_to_a_shift(line_store: Store) -> None:
    make_bothy(line_store)
    turn = shifts.create_shift(
        line_store,
        ACTOR,
        role="station_host",
        shift_date=APR11,
        start_min=540,
        end_min=1020,
        station_ref="ALP",
    )["shift"]
    shifts.sign_up(line_store, ACTOR, turn["code"], "V1")
    stay = book(line_store, "ALP-BTH/B1", "V1", APR10, APR12, shift_ref=turn["code"])
    assert stay["shift"] == turn["code"]
    with pytest.raises(ConflictError):  # V2 has no turn that weekend
        book(line_store, "ALP-BTH/B2", "V2", APR10, APR12, shift_ref=turn["code"])
    later = shifts.create_shift(
        line_store,
        ACTOR,
        role="station_host",
        shift_date=date(2026, 4, 20),
        start_min=540,
        end_min=1020,
        station_ref="ALP",
    )["shift"]
    shifts.sign_up(line_store, ACTOR, later["code"], "V3")
    with pytest.raises(ValidationError):  # the turn is nowhere near the stay
        book(line_store, "ALP-BTH/B3", "V3", APR10, APR12, shift_ref=later["code"])


def test_occupancy_and_report(line_store: Store) -> None:
    make_bothy(line_store)
    one = book(line_store, "ALP-BTH/B1", "V1", APR10, APR12)
    two = book(line_store, "ALP-BTH/B2", "V2", APR10, APR11)
    for stay in (one, two):
        bothy.record_deposit(line_store, ACTOR, stay["code"], on=APR10)
        bothy.check_in(line_store, ACTOR, stay["code"], on=APR10)
    night = bothy.occupancy(line_store, on=APR10)
    assert night["total_in_house"] == 2 and night["total_expected"] == 0
    assert [g["person"] for g in night["rooms"][0]["guests"]] == ["V1", "V2"]
    bothy.check_out(line_store, ACTOR, two["code"], key_returned=True, on=APR11)
    bothy.check_out(
        line_store,
        ACTOR,
        one["code"],
        key_returned=True,
        deduction_cents=500,
        deduction_reason="broken mug",
        on=APR12,
    )
    report = bothy.bothy_report(
        line_store, from_date=date(2026, 4, 1), to_date=date(2026, 4, 30)
    )
    assert report["nights_stayed"] == 3
    assert report["deposits_held_cents"] == 0
    assert report["deposits_refunded_cents"] == 3500
    assert report["deductions_cents"] == 500
    assert report["rooms_needing_cleaning"] == ["ALP-BTH"]
    assert report["occupancy"][0]["occupancy_percent"] == 5.0
    bothy.record_cleaning(
        line_store, ACTOR, "ALP-BTH", cleaner="Warden", kind="deep", on=APR12
    )
    report = bothy.bothy_report(
        line_store, from_date=date(2026, 4, 1), to_date=date(2026, 4, 30)
    )
    assert report["cleanings"] == 1 and report["rooms_needing_cleaning"] == []
    with pytest.raises(ValidationError):
        bothy.bothy_report(line_store, from_date=APR12, to_date=APR10)
