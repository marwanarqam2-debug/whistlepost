from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_carriage, add_steam

from whistlepost import cleaning, crew, stock, trains
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_rake(store: Store) -> None:
    for code, name in (
        ("LD01", "Lead Cleaner"),
        ("CL01", "Cleaner One"),
        ("SM01", "Sam Manager"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
    add_steam(store)
    add_carriage(store, "M123")  # 64 seats
    add_carriage(store, "M124")
    add_carriage(
        store, "B9", kind="brake_van", seats=0, length_m=12, brake_type="vacuum"
    )
    stock.set_locomotive_status(store, ACTOR, "7802", "operational", on=ON)
    for number in ("M123", "M124", "B9"):
        stock.set_vehicle_status(store, ACTOR, number, "operational", on=ON)
    trains.create_formation(
        store, ACTOR, code="F1", purpose="passenger", locomotive="7802"
    )
    for number in ("M123", "M124", "B9"):
        trains.add_vehicle_to_formation(store, ACTOR, "F1", number)
    trains.set_formation_status(store, ACTOR, "F1", "ready", on=ON)


def schedule(store: Store, **kw: object) -> dict:
    args: dict = {
        "formation_ref": "F1",
        "kind": "turnaround",
        "scheduled_on": ON,
        "window_start_min": 7 * 60,
        "window_end_min": 8 * 60,
        "lead_ref": "LD01",
        "team_size": 2,
    }
    args.update(kw)
    return cleaning.schedule_job(store, ACTOR, **args)  # type: ignore[arg-type]


def test_window_must_fit_the_work(line_store: Store) -> None:
    setup_rake(line_store)
    # Turnaround: 2 carriages at 12+7 and a brake van at 12 = 50
    # work-minutes; a team of two needs 25, one person needs 50.
    job = schedule(line_store)
    assert job["code"] == "CLN0001"
    assert job["estimated_minutes"] == 25
    assert job["tasks_total"] == 3
    with pytest.raises(ConflictError, match="overlapping"):
        schedule(line_store, window_start_min=7 * 60 + 30, window_end_min=8 * 60 + 30)
    with pytest.raises(ConflictError, match="needs about 50 minutes"):
        schedule(
            line_store,
            scheduled_on=date(2026, 6, 7),
            window_end_min=7 * 60 + 30,
            team_size=1,
        )
    with pytest.raises(ValidationError, match="kind must be"):
        schedule(line_store, kind="valet", scheduled_on=date(2026, 6, 7))
    # Exterior covers every vehicle too; interior skips nothing here
    # because the brake van rides with the rake.
    exterior = schedule(
        line_store,
        kind="exterior",
        scheduled_on=date(2026, 6, 7),
        window_end_min=9 * 60,
    )
    assert exterior["tasks_total"] == 3
    cancelled = cleaning.cancel_job(
        line_store, ACTOR, exterior["code"], note="Washer broken"
    )
    assert cancelled["status"] == "cancelled"


def test_task_failure_blocks_signoff_until_recleaned(line_store: Store) -> None:
    setup_rake(line_store)
    job = schedule(line_store)
    with pytest.raises(ConflictError, match="start it"):
        cleaning.record_task(
            line_store, ACTOR, job["code"], vehicle_ref="M123", cleaned_by_ref="CL01"
        )
    cleaning.start_job(line_store, ACTOR, job["code"], on=ON)
    cleaning.record_task(
        line_store, ACTOR, job["code"], vehicle_ref="M123", cleaned_by_ref="CL01"
    )
    cleaning.record_task(
        line_store,
        ACTOR,
        job["code"],
        vehicle_ref="M124",
        cleaned_by_ref="CL01",
        passed=False,
        note="Toilet blocked",
    )
    cleaning.record_task(
        line_store, ACTOR, job["code"], vehicle_ref="B9", cleaned_by_ref="LD01"
    )
    with pytest.raises(ConflictError, match="M124 \\(failed\\)"):
        cleaning.complete_job(
            line_store,
            ACTOR,
            job["code"],
            inspector_ref="SM01",
            quality_score=4,
            on=ON,
        )
    with pytest.raises(ConflictError, match="own clean"):
        cleaning.complete_job(
            line_store,
            ACTOR,
            job["code"],
            inspector_ref="LD01",
            quality_score=4,
            on=ON,
        )
    recleaned = cleaning.record_task(
        line_store,
        ACTOR,
        job["code"],
        vehicle_ref="M124",
        cleaned_by_ref="CL01",
        note="Toilet cleared and re-cleaned",
    )
    task = [t for t in recleaned["tasks"] if t["vehicle"] == "M124"][0]
    assert task["status"] == "done"
    assert task["attempts"] == 2
    done = cleaning.complete_job(
        line_store,
        ACTOR,
        job["code"],
        inspector_ref="SM01",
        quality_score=4,
        consumables_cents=1250,
        on=ON,
    )
    assert done["status"] == "completed"
    assert done["consumables"] == "$12.50"
    state = cleaning.formation_cleanliness(line_store, "F1", on=date(2026, 6, 7))
    assert state["clean"] is True
    stale = cleaning.formation_cleanliness(line_store, "F1", on=date(2026, 6, 9))
    assert stale["clean"] is False


def test_low_quality_fails_the_job(line_store: Store) -> None:
    setup_rake(line_store)
    job = schedule(line_store, kind="deep", window_end_min=10 * 60)
    cleaning.start_job(line_store, ACTOR, job["code"], on=ON)
    for number in ("M123", "M124", "B9"):
        cleaning.record_task(
            line_store, ACTOR, job["code"], vehicle_ref=number, cleaned_by_ref="CL01"
        )
    done = cleaning.complete_job(
        line_store, ACTOR, job["code"], inspector_ref="SM01", quality_score=2, on=ON
    )
    assert done["status"] == "failed"
    assert "quality score 2" in done["outcome_note"]
    assert cleaning.formation_cleanliness(line_store, "F1", on=ON)["clean"] is False
    report = cleaning.report(line_store, on=ON)
    assert report["by_status"]["failed"] == 1
    assert report["average_quality"] == 2.0


def test_turnaround_tied_to_service(line_store: Store) -> None:
    setup_rake(line_store)
    service = trains.plan_service(
        line_store,
        ACTOR,
        code="SVC1",
        service_date=date(2026, 6, 7),
        formation_ref="F1",
        from_station="ALP",
        to_station="BEX",
        depart_min=9 * 60,
        arrive_min=9 * 60 + 30,
    )
    assert service["code"] == "SVC1"
    # Due the day before: tomorrow's rake has no clean booked.
    due = cleaning.due_list(line_store, on=ON)
    assert due["unclean_for_tomorrow"] == [{"service": "SVC1", "formation": "F1"}]
    assert set(due["never_cleaned_carriages"]) == {"M123", "M124"}
    with pytest.raises(ConflictError, match="must finish by 08:45"):
        schedule(
            line_store,
            scheduled_on=date(2026, 6, 7),
            window_start_min=8 * 60,
            window_end_min=8 * 60 + 50,
            service_ref="SVC1",
        )
    job = schedule(
        line_store,
        scheduled_on=date(2026, 6, 7),
        window_start_min=7 * 60 + 30,
        window_end_min=8 * 60 + 30,
        service_ref="SVC1",
    )
    assert job["service"] == "SVC1 2026-06-07"
    due = cleaning.due_list(line_store, on=ON)
    assert due["unclean_for_tomorrow"] == []
    # Left scheduled past its day, the job is overdue.
    due = cleaning.due_list(line_store, on=date(2026, 6, 9))
    assert [j["code"] for j in due["overdue_jobs"]] == [job["code"]]
    assert [j["code"] for j in cleaning.list_jobs(line_store, formation_ref="F1")] == [
        job["code"]
    ]
