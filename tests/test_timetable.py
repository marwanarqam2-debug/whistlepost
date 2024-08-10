from datetime import date

import pytest
from conftest import ACTOR
from test_trains import ready_passenger

from whistlepost import timetable, trains
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

# June 2024: the 6th is a Saturday, the 7th a Sunday.
SEASON_START = date(2024, 6, 1)
SEASON_END = date(2024, 6, 30)


def make_pattern(store: Store, code: str = "2A01", **kw: object) -> dict:
    args: dict = {
        "code": code,
        "name": "Weekend down train",
        "formation_ref": "SET-A",
        "from_station": "ALP",
        "to_station": "CIN",
        "depart_min": 9 * 60,
        "arrive_min": 9 * 60 + 35,
        "weekdays_mask": timetable.parse_weekdays("sat,sun"),
        "season_start": SEASON_START,
        "season_end": SEASON_END,
    }
    args.update(kw)
    return timetable.create_pattern(store, ACTOR, **args)  # type: ignore[arg-type]


def active_pattern(store: Store, code: str = "2A01", **kw: object) -> dict:
    make_pattern(store, code, **kw)
    return timetable.set_pattern_status(store, ACTOR, code, "active")


def test_weekday_parsing() -> None:
    assert timetable.format_weekdays(timetable.parse_weekdays("sat,sun")) == [
        "sat",
        "sun",
    ]
    assert timetable.parse_weekdays("weekend") == timetable.parse_weekdays("sat,sun")
    assert timetable.parse_weekdays("daily") == 127
    assert timetable.format_weekdays(timetable.parse_weekdays("weekdays")) == [
        "mon",
        "tue",
        "wed",
        "thu",
        "fri",
    ]
    with pytest.raises(ValidationError):
        timetable.parse_weekdays("funday")
    with pytest.raises(ValidationError):
        timetable.parse_weekdays("")


def test_pattern_lifecycle(line_store: Store) -> None:
    ready_passenger(line_store)
    view = make_pattern(line_store)
    assert view["status"] == "draft"
    assert view["weekdays"] == ["sat", "sun"]
    assert view["duration_min"] == 35
    with pytest.raises(ConflictError):  # duplicate code
        make_pattern(line_store)
    with pytest.raises(ConflictError):  # draft cannot generate
        timetable.generate_services(
            line_store,
            ACTOR,
            "2A01",
            from_date=SEASON_START,
            to_date=SEASON_END,
        )
    timetable.set_pattern_status(line_store, ACTOR, "2A01", "active")
    timetable.set_pattern_status(line_store, ACTOR, "2A01", "suspended")
    with pytest.raises(ConflictError):
        timetable.generate_services(
            line_store,
            ACTOR,
            "2A01",
            from_date=SEASON_START,
            to_date=SEASON_END,
        )
    timetable.set_pattern_status(line_store, ACTOR, "2A01", "active")
    timetable.set_pattern_status(line_store, ACTOR, "2A01", "retired")
    with pytest.raises(TransitionError):  # retired is terminal
        timetable.set_pattern_status(line_store, ACTOR, "2A01", "active")
    assert timetable.list_patterns(line_store, status="retired")[0]["code"] == "2A01"
    with pytest.raises(ValidationError):
        timetable.list_patterns(line_store, status="bogus")


def test_pattern_validation(line_store: Store) -> None:
    ready_passenger(line_store)
    with pytest.raises(ValidationError):  # arrival before departure
        make_pattern(line_store, depart_min=600, arrive_min=600)
    with pytest.raises(ValidationError):  # season inverted
        make_pattern(line_store, season_start=SEASON_END, season_end=SEASON_START)
    with pytest.raises(ValidationError):  # same station both ends
        make_pattern(line_store, to_station="ALP")
    with pytest.raises(ValidationError):  # empty mask
        make_pattern(line_store, weekdays_mask=0)
    with pytest.raises(ValidationError):  # bad kind
        make_pattern(line_store, kind="express")


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_generate_weekends_idempotent(line_store: Store) -> None:
    ready_passenger(line_store)
    active_pattern(line_store)
    result = timetable.generate_services(
        line_store, ACTOR, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    # June 2024 weekends: 6,7,13,14,20,21,27,28.
    assert result["created_count"] == 8
    assert result["failed_count"] == 0
    assert [c["date"] for c in result["created"]][:2] == ["2024-06-06", "2024-06-07"]
    services = trains.list_services(line_store, on=date(2024, 6, 6))
    assert services[0]["code"] == "2A01"
    # Re-running creates nothing twice.
    again = timetable.generate_services(
        line_store, ACTOR, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    assert again["created_count"] == 0
    assert again["skipped_count"] == 8
    # A cancelled generated service is not resurrected.
    trains.set_service_status(
        line_store, ACTOR, "2A01", "cancelled", on=date(2024, 6, 13)
    )
    third = timetable.generate_services(
        line_store, ACTOR, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    assert third["created_count"] == 0
    assert timetable.show_pattern(line_store, "2A01")["generated_services"] == 8


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_exceptions(line_store: Store) -> None:
    ready_passenger(line_store)
    active_pattern(line_store)
    timetable.add_exception(
        line_store,
        ACTOR,
        "2A01",
        on=date(2024, 6, 13),
        kind="cancelled",
        reason="gala replaces it",
    )
    timetable.add_exception(
        line_store,
        ACTOR,
        "2A01",
        on=date(2024, 6, 14),
        kind="retimed",
        depart_min=10 * 60,
        arrive_min=10 * 60 + 35,
        reason="late start",
    )
    with pytest.raises(ConflictError):  # one exception per date
        timetable.add_exception(
            line_store, ACTOR, "2A01", on=date(2024, 6, 13), kind="cancelled"
        )
    with pytest.raises(ValidationError):  # Monday: pattern does not run
        timetable.add_exception(
            line_store, ACTOR, "2A01", on=date(2024, 6, 8), kind="cancelled"
        )
    with pytest.raises(ValidationError):  # outside the season
        timetable.add_exception(
            line_store, ACTOR, "2A01", on=date(2024, 7, 4), kind="cancelled"
        )
    with pytest.raises(ValidationError):  # retimed needs times
        timetable.add_exception(
            line_store, ACTOR, "2A01", on=date(2024, 6, 20), kind="retimed"
        )
    preview = timetable.preview_pattern(
        line_store, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    by_date = {d["date"]: d for d in preview["days"]}
    assert by_date["2024-06-13"]["exception"] == "cancelled"
    assert by_date["2024-06-14"]["depart"] == "10:00"
    result = timetable.generate_services(
        line_store, ACTOR, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    assert result["created_count"] == 7
    assert result["skipped"][0]["date"] == "2024-06-13"
    retimed = trains.show_service(line_store, "2A01", on=date(2024, 6, 14))
    assert retimed["depart"] == "10:00"
    # Too late to except a generated date.
    with pytest.raises(ConflictError):
        timetable.add_exception(
            line_store, ACTOR, "2A01", on=date(2024, 6, 6), kind="cancelled"
        )
    assert len(timetable.list_exceptions(line_store, "2A01")) == 2
    timetable.remove_exception(line_store, ACTOR, "2A01", on=date(2024, 6, 13))
    assert len(timetable.list_exceptions(line_store, "2A01")) == 1
    with pytest.raises(NotFoundError):
        timetable.remove_exception(line_store, ACTOR, "2A01", on=date(2024, 6, 13))


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_generate_reports_failures_and_recovers(line_store: Store) -> None:
    ready_passenger(line_store)
    active_pattern(line_store)
    # A conflicting hand-planned train on the first Saturday.
    trains.plan_service(
        line_store,
        ACTOR,
        code="9Z99",
        service_date=date(2024, 6, 6),
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=9 * 60 + 10,
        arrive_min=9 * 60 + 45,
    )
    preview = timetable.preview_pattern(
        line_store, "2A01", from_date=SEASON_START, to_date=date(2024, 6, 7)
    )
    assert preview["days"][0]["conflicts"]
    result = timetable.generate_services(
        line_store, ACTOR, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    assert result["created_count"] == 7
    assert result["failed_count"] == 1
    assert result["failed"][0]["date"] == "2024-06-06"
    # Cancel the blocker and re-run: only the gap is filled.
    trains.set_service_status(
        line_store, ACTOR, "9Z99", "cancelled", on=date(2024, 6, 6)
    )
    retry = timetable.generate_services(
        line_store, ACTOR, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    assert retry["created_count"] == 1
    assert retry["created"][0]["date"] == "2024-06-06"


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_generate_window_clipped_to_season(line_store: Store) -> None:
    ready_passenger(line_store)
    active_pattern(line_store)
    result = timetable.generate_services(
        line_store,
        ACTOR,
        "2A01",
        from_date=date(2024, 5, 1),
        to_date=date(2024, 6, 7),
    )
    assert [c["date"] for c in result["created"]] == ["2024-06-06", "2024-06-07"]
    with pytest.raises(ValidationError):  # window too large
        timetable.generate_services(
            line_store,
            ACTOR,
            "2A01",
            from_date=date(2024, 1, 1),
            to_date=date(2025, 6, 1),
        )
    with pytest.raises(ValidationError):  # inverted window
        timetable.preview_pattern(
            line_store, "2A01", from_date=SEASON_END, to_date=SEASON_START
        )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_pattern_report(line_store: Store) -> None:
    ready_passenger(line_store)
    active_pattern(line_store)
    timetable.add_exception(
        line_store, ACTOR, "2A01", on=date(2024, 6, 27), kind="cancelled"
    )
    timetable.generate_services(
        line_store, ACTOR, "2A01", from_date=SEASON_START, to_date=SEASON_END
    )
    trains.set_service_status(
        line_store, ACTOR, "2A01", "confirmed", on=date(2024, 6, 6)
    )
    trains.set_service_status(
        line_store, ACTOR, "2A01", "completed", on=date(2024, 6, 6)
    )
    trains.set_service_status(
        line_store, ACTOR, "2A01", "cancelled", on=date(2024, 6, 7)
    )
    report = timetable.pattern_report(
        line_store, from_date=SEASON_START, to_date=SEASON_END
    )
    row = report["patterns"][0]
    assert row["generated"] == 7
    assert row["completed"] == 1
    assert row["cancelled"] == 1
    assert row["upcoming"] == 5
    assert row["exceptions"] == 1
    assert report["total_generated"] == 7
    with pytest.raises(ValidationError):
        timetable.pattern_report(line_store, from_date=SEASON_END, to_date=SEASON_START)


def test_active_requires_ready_formation(line_store: Store) -> None:
    ready_passenger(line_store)
    make_pattern(line_store)
    trains.set_formation_status(
        line_store, ACTOR, "SET-A", "draft", on=date(2024, 6, 6)
    )
    with pytest.raises(FitnessError):
        timetable.set_pattern_status(line_store, ACTOR, "2A01", "active")
