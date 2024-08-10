from datetime import date

import pytest
from conftest import ACTOR
from test_trains import ON, ready_passenger

from whistlepost import maintenance, stock, trains
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store


def test_safety_defect_stops_locomotive(line_store: Store) -> None:
    ready_passenger(line_store)
    defect = maintenance.report_defect(
        line_store,
        ACTOR,
        title="Cracked driving wheel tyre",
        severity="safety",
        locomotive="7802",
        reported_on=ON,
    )
    # Operational stock with a safety defect goes straight to maintenance.
    loco = stock.show_locomotive(line_store, "7802", on=ON)
    assert loco["status"] == "maintenance"
    view = trains.show_formation(line_store, "SET-A", on=ON)
    assert view["fit"] is False
    assert any("safety defect" in p for p in view["problems"])
    # It cannot return to service while the defect is open.
    with pytest.raises(FitnessError, match="safety defect"):
        stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    maintenance.set_defect_status(
        line_store,
        ACTOR,
        defect["id"],
        "resolved",
        resolution="Tyre replaced and profiled",
        on=ON,
    )
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    assert trains.show_formation(line_store, "SET-A", on=ON)["fit"] is True


def test_minor_defect_does_not_stop_trains(line_store: Store) -> None:
    ready_passenger(line_store)
    maintenance.report_defect(
        line_store,
        ACTOR,
        title="Torn seat cover",
        severity="minor",
        vehicle="SET-A-1",
        reported_on=ON,
    )
    assert trains.show_formation(line_store, "SET-A", on=ON)["fit"] is True
    assert len(maintenance.list_defects(line_store, severity="minor")) == 1
    with pytest.raises(ValidationError, match="exactly one"):
        maintenance.report_defect(line_store, ACTOR, title="x", severity="minor")
    with pytest.raises(ValidationError, match="resolution"):
        defect = maintenance.list_defects(line_store)[0]
        maintenance.set_defect_status(line_store, ACTOR, defect["id"], "resolved")


def test_major_vehicle_defect_blocks_formation(line_store: Store) -> None:
    ready_passenger(line_store)
    maintenance.report_defect(
        line_store,
        ACTOR,
        title="Brake cylinder leaking",
        severity="major",
        vehicle="SET-A-2",
        reported_on=ON,
    )
    # Major defects do not auto-withdraw, but the formation is unfit.
    assert stock.show_vehicle(line_store, "SET-A-2", on=ON)["status"] == "operational"
    view = trains.show_formation(line_store, "SET-A", on=ON)
    assert any("major defect" in p for p in view["problems"])


def test_job_completion_resolves_defect_and_renews_exam(line_store: Store) -> None:
    ready_passenger(line_store)
    defect = maintenance.report_defect(
        line_store,
        ACTOR,
        title="Injector blowing",
        severity="major",
        locomotive="7802",
        reported_on=ON,
    )
    job = maintenance.create_job(
        line_store,
        ACTOR,
        title="Replace injector",
        kind="repair",
        scheduled_on=date(2024, 6, 10),
        locomotive="7802",
        defect_id=defect["id"],
        cost_cents=45000,
    )
    with pytest.raises(ValidationError, match="not on"):
        maintenance.create_job(
            line_store,
            ACTOR,
            title="Wrong asset",
            kind="repair",
            scheduled_on=ON,
            vehicle="SET-A-1",
            defect_id=defect["id"],
        )
    maintenance.set_job_status(line_store, ACTOR, job["id"], "in_progress")
    done = maintenance.set_job_status(
        line_store,
        ACTOR,
        job["id"],
        "completed",
        on=date(2024, 6, 11),
        cost_cents=51250,
        resolution="Injector replaced, steam test passed",
    )
    assert done["cost_cents"] == 51250
    assert maintenance.show_defect(line_store, defect["id"])["status"] == "resolved"
    with pytest.raises(ConflictError, match="already resolved"):
        maintenance.create_job(
            line_store,
            ACTOR,
            title="Again",
            kind="repair",
            scheduled_on=ON,
            locomotive="7802",
            defect_id=defect["id"],
        )
    # Exam job renews the exam date, never backwards.
    exam = maintenance.create_job(
        line_store,
        ACTOR,
        title="Annual exam",
        kind="exam",
        scheduled_on=date(2024, 6, 12),
        vehicle="SET-A-1",
    )
    maintenance.set_job_status(line_store, ACTOR, exam["id"], "in_progress")
    with pytest.raises(ValidationError, match="next exam"):
        maintenance.set_job_status(line_store, ACTOR, exam["id"], "completed", on=ON)
    maintenance.set_job_status(
        line_store,
        ACTOR,
        exam["id"],
        "completed",
        on=date(2024, 6, 12),
        next_exam_due=date(2028, 6, 12),
    )
    vehicle = stock.show_vehicle(line_store, "SET-A-1", on=ON)
    assert vehicle["exam_due"] == "2028-06-12"


def test_maintenance_report(line_store: Store) -> None:
    ready_passenger(line_store)
    maintenance.report_defect(
        line_store,
        ACTOR,
        title="a",
        severity="minor",
        vehicle="SET-A-1",
        reported_on=ON,
    )
    maintenance.report_defect(
        line_store,
        ACTOR,
        title="b",
        severity="major",
        vehicle="SET-A-2",
        reported_on=ON,
    )
    overdue = maintenance.create_job(
        line_store,
        ACTOR,
        title="Late job",
        kind="inspection",
        scheduled_on=date(2024, 6, 1),
        locomotive="7802",
    )
    job = maintenance.create_job(
        line_store,
        ACTOR,
        title="Paint",
        kind="overhaul",
        scheduled_on=ON,
        vehicle="SET-A-1",
        cost_cents=100000,
    )
    maintenance.set_job_status(line_store, ACTOR, job["id"], "in_progress")
    maintenance.set_job_status(line_store, ACTOR, job["id"], "completed", on=ON)
    report = maintenance.maintenance_report(
        line_store, from_date=date(2024, 6, 1), to_date=date(2024, 6, 30), on=ON
    )
    assert report["open_defects"] == {"minor": 1, "major": 1, "safety": 0}
    assert report["overdue_jobs"] == 1
    assert report["completed_jobs"] == 1
    assert report["spend_cents"] == 100000
    assert report["spend_by_kind"][0]["kind"] == "overhaul"
    assert maintenance.list_jobs(line_store, overdue_on=ON)[0]["id"] == overdue["id"]
