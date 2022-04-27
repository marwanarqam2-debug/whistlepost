from datetime import date

import pytest
from conftest import ACTOR
from test_trains import plan, ready_passenger

from whistlepost import actuals, trains
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def confirmed(store: Store, code: str = "2A01", **kw: object) -> dict:
    plan(store, code, **kw)
    return trains.set_service_status(store, ACTOR, code, "confirmed", on=ON)


def test_record_ran_completes_service(line_store: Store) -> None:
    ready_passenger(line_store)
    confirmed(line_store)
    view = actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_depart_min=9 * 60 + 4,
        actual_arrive_min=9 * 60 + 44,
    )
    assert view["outcome"] == "ran"
    assert view["depart_delay_min"] == 4
    assert view["arrive_delay_min"] == 9
    assert view["on_time"] is False
    # Gross lost: 4 late start + 5 extra running minutes.
    assert view["gross_lost_min"] == 9
    assert view["service_status"] == "completed"
    with pytest.raises(ConflictError):  # one actual per service
        actuals.record_actual(
            line_store,
            ACTOR,
            "2A01",
            on=ON,
            actual_depart_min=9 * 60,
            actual_arrive_min=9 * 60 + 35,
        )


def test_record_requires_confirmed(line_store: Store) -> None:
    ready_passenger(line_store)
    plan(line_store)  # still planned
    with pytest.raises(ConflictError):
        actuals.record_actual(
            line_store,
            ACTOR,
            "2A01",
            on=ON,
            actual_depart_min=9 * 60,
            actual_arrive_min=9 * 60 + 35,
        )
    with pytest.raises(NotFoundError):
        actuals.show_actual(line_store, "2A01", on=ON)


def test_record_validation(line_store: Store) -> None:
    ready_passenger(line_store)
    confirmed(line_store)
    with pytest.raises(ValidationError):  # ran needs both times
        actuals.record_actual(
            line_store, ACTOR, "2A01", on=ON, actual_depart_min=9 * 60
        )
    with pytest.raises(ValidationError):  # arrival before departure
        actuals.record_actual(
            line_store,
            ACTOR,
            "2A01",
            on=ON,
            actual_depart_min=9 * 60 + 40,
            actual_arrive_min=9 * 60 + 35,
        )
    with pytest.raises(ValidationError):  # cancelled needs a reason code
        actuals.record_actual(line_store, ACTOR, "2A01", on=ON, outcome="cancelled")
    with pytest.raises(ValidationError):  # cancelled takes no times
        actuals.record_actual(
            line_store,
            ACTOR,
            "2A01",
            on=ON,
            outcome="cancelled",
            actual_depart_min=9 * 60,
            reason_code="weather",
        )
    with pytest.raises(ValidationError):  # unknown outcome
        actuals.record_actual(line_store, ACTOR, "2A01", on=ON, outcome="vanished")


def test_cancelled_and_part_cancelled(line_store: Store) -> None:
    ready_passenger(line_store)
    confirmed(line_store, "2A01")
    view = actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        outcome="cancelled",
        reason_code="locomotive_failure",
        notes="failed at shed",
    )
    assert view["service_status"] == "cancelled"
    assert view["actual_depart"] is None
    with pytest.raises(ConflictError):  # no delay on a cancelled train
        actuals.add_delay(
            line_store, ACTOR, "2A01", on=ON, minutes=5, cause_code="locomotive"
        )
    confirmed(line_store, "2A03", depart_min=11 * 60, arrive_min=11 * 60 + 35)
    view = actuals.record_actual(
        line_store,
        ACTOR,
        "2A03",
        on=ON,
        outcome="part_cancelled",
        actual_depart_min=11 * 60 + 12,
        reason_code="infrastructure",
    )
    assert view["service_status"] == "completed"
    assert view["depart_delay_min"] == 12
    assert view["arrive_delay_min"] is None
    assert view["gross_lost_min"] == 12


def test_delay_attribution_cap_and_recovery(line_store: Store) -> None:
    ready_passenger(line_store)
    confirmed(line_store)
    # Departed 10 late, arrived 3 late: 10 lost, 7 recovered.
    view = actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_depart_min=9 * 60 + 10,
        actual_arrive_min=9 * 60 + 38,
    )
    assert view["gross_lost_min"] == 10
    assert view["recovered_min"] == 7
    assert view["on_time"] is True
    actuals.add_delay(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        minutes=6,
        cause_code="crew",
        station_ref="ALP",
        description="guard late",
    )
    view = actuals.add_delay(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        minutes=4,
        cause_code="signalling",
        station_ref="BEX",
    )
    assert view["attributed_min"] == 10
    assert view["unattributed_min"] == 0
    assert view["delay_by_cause"] == {"crew": 6, "signalling": 4}
    with pytest.raises(ConflictError):  # beyond the gross loss
        actuals.add_delay(
            line_store, ACTOR, "2A01", on=ON, minutes=1, cause_code="weather"
        )
    with pytest.raises(ValidationError):
        actuals.add_delay(
            line_store, ACTOR, "2A01", on=ON, minutes=1, cause_code="aliens"
        )
    delays = actuals.list_delays(line_store, "2A01", on=ON)
    assert [d["station"] for d in delays] == ["ALP", "BEX"]


def test_amend_actual(line_store: Store) -> None:
    ready_passenger(line_store)
    confirmed(line_store)
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_depart_min=9 * 60 + 10,
        actual_arrive_min=9 * 60 + 50,
    )
    actuals.add_delay(
        line_store, ACTOR, "2A01", on=ON, minutes=12, cause_code="locomotive"
    )
    # Correcting the arrival earlier would strand attributed delay.
    with pytest.raises(ConflictError):
        actuals.amend_actual(
            line_store,
            ACTOR,
            "2A01",
            on=ON,
            actual_arrive_min=9 * 60 + 40,
            reason="signalman misread the clock",
        )
    view = actuals.amend_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_arrive_min=9 * 60 + 48,
        reason="signalman misread the clock",
    )
    assert view["arrive_delay_min"] == 13
    assert view["amended"] is True
    with pytest.raises(ValidationError):  # reason required
        actuals.amend_actual(
            line_store, ACTOR, "2A01", on=ON, actual_arrive_min=9 * 60 + 47, reason=""
        )


def test_knock_on_turnaround(line_store: Store) -> None:
    ready_passenger(line_store)
    confirmed(line_store, "2A01")
    # Return working booked 25 minutes after the booked arrival.
    plan(
        line_store,
        "2A02",
        from_station="CIN",
        to_station="ALP",
        depart_min=10 * 60,
        arrive_min=10 * 60 + 35,
    )
    trains.set_service_status(line_store, ACTOR, "2A02", "confirmed", on=ON)
    view = actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_depart_min=9 * 60 + 15,
        actual_arrive_min=9 * 60 + 52,
    )
    knock = view["knock_on"]
    assert knock is not None
    assert knock["next_service"] == "2A02"
    assert knock["turnaround_available_min"] == 8
    assert knock["at_risk"] is True


def test_missing_and_report(line_store: Store) -> None:
    ready_passenger(line_store)
    confirmed(line_store, "2A01")
    confirmed(line_store, "2A03", depart_min=11 * 60, arrive_min=11 * 60 + 35)
    confirmed(line_store, "2A05", depart_min=13 * 60, arrive_min=13 * 60 + 35)
    missing = actuals.missing_actuals(line_store, from_date=ON, to_date=ON)
    assert missing["missing_count"] == 3
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A01",
        on=ON,
        actual_depart_min=9 * 60 + 2,
        actual_arrive_min=9 * 60 + 37,
    )
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A03",
        on=ON,
        actual_depart_min=11 * 60 + 20,
        actual_arrive_min=12 * 60 + 5,
    )
    actuals.add_delay(
        line_store, ACTOR, "2A03", on=ON, minutes=20, cause_code="weather"
    )
    actuals.record_actual(
        line_store,
        ACTOR,
        "2A05",
        on=ON,
        outcome="cancelled",
        reason_code="crew_unavailable",
    )
    assert (
        actuals.missing_actuals(line_store, from_date=ON, to_date=ON)["missing_count"]
        == 0
    )
    report = actuals.punctuality_report(line_store, from_date=ON, to_date=ON)
    assert report["recorded"] == 3
    assert report["ran"] == 2
    assert report["cancelled"] == 1
    assert report["on_time"] == 1
    assert report["on_time_percent"] == 50.0
    assert report["cancellations_by_reason"] == {"crew_unavailable": 1}
    assert report["delay_by_cause"][0]["cause"] == "weather"
    assert report["attributed_delay_min"] == 20
    assert report["worst_arrivals"][0]["service"] == "2A03"
    assert report["worst_arrivals"][0]["arrive_delay_min"] == 30
    with pytest.raises(ValidationError):
        actuals.punctuality_report(line_store, from_date=ON, to_date=date(2026, 6, 1))
    with pytest.raises(ValidationError):
        actuals.missing_actuals(line_store, from_date=ON, to_date=date(2026, 6, 1))
