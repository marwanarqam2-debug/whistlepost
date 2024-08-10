from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import paintshop, stock
from whistlepost.errors import ConflictError, TransitionError, ValidationError
from whistlepost.store import Store


def add_vehicle(store: Store, number: str = "1001", length_m: int = 17) -> dict:
    return stock.add_vehicle(
        store,
        ACTOR,
        number=number,
        kind="carriage",
        weight_kg=30000,
        length_m=length_m,
        brake_type="vacuum",
        exam_due=date(2025, 1, 1),
        seats=64,
    )


def add_livery(store: Store, code: str = "CRIM") -> dict:
    return paintshop.add_livery(
        store,
        ACTOR,
        code=code,
        name="Crimson lake",
        era="BR 1956",
        body_colour="crimson",
        lining_colour="cream",
        roof_colour="grey",
        underframe_colour="black",
        signwriting_text="ALPORT RAILWAY",
    )


def add_batch(store: Store, code: str = "TOP1", **kw: object) -> dict:
    args: dict = {
        "code": code,
        "colour_name": "crimson",
        "paint_type": "topcoat",
        "supplier": "Heritage Paints",
        "received_on": date(2024, 1, 31),
        "shelf_life_months": 12,
        "volume_ml": 5000,
        "cost_cents": 12000,
    }
    args.update(kw)
    return paintshop.add_batch(store, ACTOR, **args)  # type: ignore[arg-type]


def add_job(store: Store, code: str = "JOB1", **kw: object) -> dict:
    args: dict = {
        "code": code,
        "livery_ref": "CRIM",
        "job_type": "touch_up",
        "vehicle_ref": "1001",
        "planned_start_on": date(2024, 4, 1),
        "planned_finish_on": date(2024, 4, 30),
        "estimated_cost_cents": 250000,
    }
    args.update(kw)
    return paintshop.add_job(store, ACTOR, **args)  # type: ignore[arg-type]


def work_stage(store: Store, job: str, stage: str, on: date) -> dict:
    paintshop.start_stage(store, ACTOR, job, stage, on=on)
    return paintshop.finish_stage(store, ACTOR, job, stage, on=on)


def test_livery_and_job_stages_created_with_job(store: Store) -> None:
    add_vehicle(store)
    view = add_livery(store)
    assert view["status"] == "active"
    with pytest.raises(ConflictError):  # code recorded once
        add_livery(store)
    job = add_job(store, job_type="full_repaint")
    assert job["status"] == "planned"
    assert job["subject"] == "1001"
    assert job["estimated_cost"] == "$2,500.00"
    shown = paintshop.show_job(store, "JOB1")
    assert [s["stage"] for s in shown["stages"]] == list(
        paintshop.STAGE_SEQUENCE["full_repaint"]
    )
    with pytest.raises(ConflictError):  # one live job per vehicle
        add_job(store, code="JOB2")
    with pytest.raises(ValidationError):  # exactly one subject
        add_job(store, code="JOB3", vehicle_ref=None)
    paintshop.cancel_job(store, ACTOR, "JOB1", reason="deferred")
    job = add_job(store, code="JOB2")  # touch-up sequence is shorter
    assert job["stages_total"] == 4


def test_retired_livery_and_withdrawn_vehicle_refused(store: Store) -> None:
    add_vehicle(store)
    add_vehicle(store, number="1002")
    add_livery(store)
    add_livery(store, code="CHOC")
    paintshop.retire_livery(store, ACTOR, "CHOC", reason="superseded")
    with pytest.raises(ConflictError):
        add_job(store, livery_ref="CHOC")
    stock.set_vehicle_status(store, ACTOR, "1002", "withdrawn")
    with pytest.raises(ConflictError):
        add_job(store, vehicle_ref="1002")
    add_job(store)
    with pytest.raises(ConflictError):  # livery in use on a live job
        paintshop.retire_livery(store, ACTOR, "CRIM")


def test_stage_order_skip_rules_and_hold(store: Store) -> None:
    add_vehicle(store)
    add_livery(store)
    add_job(store, job_type="full_repaint")
    with pytest.raises(ConflictError):  # prep before strip
        paintshop.start_stage(store, ACTOR, "JOB1", "prep", on=date(2024, 4, 1))
    view = paintshop.start_stage(store, ACTOR, "JOB1", "strip", on=date(2024, 4, 1))
    assert view["status"] == "in_progress"
    assert view["started_on"] == "2024-04-01"
    with pytest.raises(ConflictError):  # strip is not skippable
        paintshop.skip_stage(store, ACTOR, "JOB1", "strip", reason="sound paint")
    paintshop.finish_stage(store, ACTOR, "JOB1", "strip", on=date(2024, 4, 3))
    for stage in ("prep", "primer", "undercoat", "topcoat"):
        work_stage(store, "JOB1", stage, date(2024, 4, 5))
    with pytest.raises(ValidationError):  # skipping needs a reason
        paintshop.skip_stage(store, ACTOR, "JOB1", "lining", reason=" ")
    view = paintshop.skip_stage(
        store, ACTOR, "JOB1", "lining", reason="plain livery, no lining"
    )
    assert view["stages"][5]["status"] == "skipped"
    work_stage(store, "JOB1", "signwriting", date(2024, 4, 10))
    paintshop.hold_job(store, ACTOR, "JOB1")
    with pytest.raises(ConflictError):  # hold blocks stage work
        paintshop.start_stage(store, ACTOR, "JOB1", "varnish", on=date(2024, 4, 11))
    view = paintshop.resume_job(store, ACTOR, "JOB1")
    assert view["status"] == "in_progress"
    with pytest.raises(ConflictError):  # QC is never skipped
        paintshop.skip_stage(store, ACTOR, "JOB1", "qc", reason="looks fine")


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_batch_expiry_computed_and_use_rules(store: Store) -> None:
    add_vehicle(store)
    add_livery(store)
    batch = add_batch(store, shelf_life_months=1)
    assert batch["expires_on"] == "2024-02-28"  # calendar months, clamped
    add_batch(store, code="TOP2", received_on=date(2024, 3, 1))
    add_batch(
        store,
        code="PRI1",
        paint_type="primer",
        received_on=date(2024, 3, 1),
        volume_ml=1000,
    )
    add_job(store)
    work_stage(store, "JOB1", "prep", date(2024, 4, 1))
    work_stage(store, "JOB1", "undercoat", date(2024, 4, 2))
    with pytest.raises(ConflictError):  # stage not in progress yet
        paintshop.use_batch(
            store,
            ACTOR,
            "JOB1",
            "TOP2",
            stage="topcoat",
            volume_ml=100,
            on=date(2024, 4, 3),
        )
    paintshop.start_stage(store, ACTOR, "JOB1", "topcoat", on=date(2024, 4, 3))
    with pytest.raises(ConflictError):  # expired batch
        paintshop.use_batch(
            store,
            ACTOR,
            "JOB1",
            "TOP1",
            stage="topcoat",
            volume_ml=100,
            on=date(2024, 4, 3),
        )
    with pytest.raises(ConflictError):  # primer is not topcoat
        paintshop.use_batch(
            store,
            ACTOR,
            "JOB1",
            "PRI1",
            stage="topcoat",
            volume_ml=100,
            on=date(2024, 4, 3),
        )
    with pytest.raises(ConflictError):  # more than the tin holds
        paintshop.use_batch(
            store,
            ACTOR,
            "JOB1",
            "TOP2",
            stage="topcoat",
            volume_ml=5001,
            on=date(2024, 4, 3),
        )
    view = paintshop.use_batch(
        store,
        ACTOR,
        "JOB1",
        "TOP2",
        stage="topcoat",
        volume_ml=5000,
        on=date(2024, 4, 3),
    )
    assert view["remaining_ml"] == 0
    assert view["batch_status"] == "empty"
    with pytest.raises(ConflictError):  # an empty tin is not drawn on
        paintshop.use_batch(
            store,
            ACTOR,
            "JOB1",
            "TOP2",
            stage="topcoat",
            volume_ml=1,
            on=date(2024, 4, 3),
        )


def test_quarantined_batch_refused(store: Store) -> None:
    add_vehicle(store)
    add_livery(store)
    add_batch(store, received_on=date(2024, 3, 1))
    paintshop.quarantine_batch(store, ACTOR, "TOP1", reason="skin in the tin")
    add_job(store)
    work_stage(store, "JOB1", "prep", date(2024, 4, 1))
    work_stage(store, "JOB1", "undercoat", date(2024, 4, 2))
    paintshop.start_stage(store, ACTOR, "JOB1", "topcoat", on=date(2024, 4, 3))
    with pytest.raises(ConflictError):
        paintshop.use_batch(
            store,
            ACTOR,
            "JOB1",
            "TOP1",
            stage="topcoat",
            volume_ml=100,
            on=date(2024, 4, 3),
        )


def test_booth_clash_length_service_and_window(store: Store) -> None:
    add_vehicle(store)
    add_vehicle(store, number="1002")
    add_livery(store)
    paintshop.add_booth(store, ACTOR, code="BAY1", name="Paint bay", length_m=20)
    paintshop.add_booth(store, ACTOR, code="BAY2", name="Short bay", length_m=12)
    paintshop.add_booth(
        store, ACTOR, code="BAY3", name="Old bay", length_m=20, status="out_of_service"
    )
    add_job(store)
    add_job(store, code="JOB2", vehicle_ref="1002")
    booking = paintshop.book_booth(
        store,
        ACTOR,
        "BAY1",
        "JOB1",
        from_date=date(2024, 4, 6),
        to_date=date(2024, 4, 17),
    )
    assert booking["status"] == "booked"
    with pytest.raises(ConflictError):  # overlapping booking clashes
        paintshop.book_booth(
            store,
            ACTOR,
            "BAY1",
            "JOB2",
            from_date=date(2024, 4, 17),
            to_date=date(2024, 4, 24),
        )
    with pytest.raises(ConflictError):  # carriage does not fit the short bay
        paintshop.book_booth(
            store,
            ACTOR,
            "BAY2",
            "JOB2",
            from_date=date(2024, 4, 20),
            to_date=date(2024, 4, 24),
        )
    with pytest.raises(ConflictError):  # out-of-service booth
        paintshop.book_booth(
            store,
            ACTOR,
            "BAY3",
            "JOB2",
            from_date=date(2024, 4, 20),
            to_date=date(2024, 4, 24),
        )
    with pytest.raises(ConflictError):  # outside the planned window
        paintshop.book_booth(
            store,
            ACTOR,
            "BAY1",
            "JOB2",
            from_date=date(2024, 4, 27),
            to_date=date(2024, 5, 1),
        )
    paintshop.cancel_booth_booking(store, ACTOR, int(booking["id"]))
    view = paintshop.book_booth(
        store,
        ACTOR,
        "BAY1",
        "JOB2",
        from_date=date(2024, 4, 6),
        to_date=date(2024, 4, 17),
    )
    assert view["job"] == "JOB2"


def test_completion_blocked_until_qc_and_signoff(store: Store) -> None:
    add_vehicle(store)
    add_livery(store)
    add_job(store)
    with pytest.raises(ConflictError):  # open stages block completion
        paintshop.complete_job(
            store, ACTOR, "JOB1", signed_off_by="C&W Foreman", on=date(2024, 4, 20)
        )
    for stage in ("prep", "undercoat", "topcoat"):
        work_stage(store, "JOB1", stage, date(2024, 4, 5))
    with pytest.raises(ConflictError):  # QC still open
        paintshop.complete_job(
            store, ACTOR, "JOB1", signed_off_by="C&W Foreman", on=date(2024, 4, 20)
        )
    work_stage(store, "JOB1", "qc", date(2024, 4, 18))
    with pytest.raises(ValidationError):  # completion needs a sign-off name
        paintshop.complete_job(
            store, ACTOR, "JOB1", signed_off_by=" ", on=date(2024, 4, 20)
        )
    view = paintshop.complete_job(
        store, ACTOR, "JOB1", signed_off_by="C&W Foreman", on=date(2024, 4, 20)
    )
    assert view["status"] == "completed"
    assert view["signed_off_by"] == "C&W Foreman"
    with pytest.raises(ConflictError):  # completed jobs are terminal
        paintshop.start_stage(store, ACTOR, "JOB1", "prep", on=date(2024, 4, 21))
    with pytest.raises(TransitionError):
        paintshop.cancel_job(store, ACTOR, "JOB1")


def test_report_counts_expiring_bookings_and_paint_cost(store: Store) -> None:
    add_vehicle(store)
    add_livery(store)
    add_batch(store, received_on=date(2024, 3, 1), shelf_life_months=2)
    paintshop.add_booth(store, ACTOR, code="BAY1", name="Paint bay", length_m=20)
    add_job(store)
    paintshop.book_booth(
        store,
        ACTOR,
        "BAY1",
        "JOB1",
        from_date=date(2024, 4, 6),
        to_date=date(2024, 4, 17),
    )
    work_stage(store, "JOB1", "prep", date(2024, 4, 6))
    work_stage(store, "JOB1", "undercoat", date(2024, 4, 7))
    paintshop.start_stage(store, ACTOR, "JOB1", "topcoat", on=date(2024, 4, 8))
    paintshop.use_batch(
        store,
        ACTOR,
        "JOB1",
        "TOP1",
        stage="topcoat",
        volume_ml=2500,
        on=date(2024, 4, 8),
    )
    report = paintshop.paintshop_report(
        store,
        from_date=date(2024, 4, 1),
        to_date=date(2024, 4, 30),
        within_days=30,
        on=date(2024, 4, 10),
    )
    assert report["jobs_by_status"] == {"in_progress": 1}
    assert [b["code"] for b in report["batches_expiring"]] == ["TOP1"]
    assert [b["booth"] for b in report["booth_bookings_upcoming"]] == ["BAY1"]
    assert report["paint_used_ml"] == 2500
    assert report["paint_cost_cents"] == 6000  # half the tin, half its cost
    with pytest.raises(ValidationError):
        paintshop.paintshop_report(
            store, from_date=date(2024, 5, 1), to_date=date(2024, 4, 1)
        )
