from datetime import date

import pytest
from conftest import ACTOR
from test_stock import add_steam

from whistlepost import infrastructure as infra
from whistlepost import line, stock, trains
from whistlepost.errors import ConflictError, TransitionError, ValidationError
from whistlepost.store import Store

ON = date(2024, 6, 1)


def test_inspection_fail_restricts_and_pass_reopens(line_store: Store) -> None:
    view = infra.record_inspection(
        line_store,
        ACTOR,
        kind="track",
        result="fail",
        section="S1",
        inspected_on=ON,
        notes="broken rail joint",
    )
    assert view["next_due"] == "2024-08-30"  # 90-day track cycle
    assert line.show_section(line_store, "S1")["status"] == "restricted"
    infra.record_inspection(
        line_store, ACTOR, kind="track", result="pass", section="S1", inspected_on=ON
    )
    assert line.show_section(line_store, "S1")["status"] == "open"


def test_safety_finding_blocks_reopen(line_store: Store) -> None:
    view = infra.record_inspection(
        line_store,
        ACTOR,
        kind="signalling",
        result="advisory",
        section="S2",
        inspected_on=ON,
    )
    finding = infra.add_finding(
        line_store, ACTOR, view["id"], title="signal wire frayed", severity="safety"
    )
    assert finding["due_on"] == "2024-06-08"  # safety: 7 days
    assert line.show_section(line_store, "S2")["status"] == "restricted"
    infra.record_inspection(
        line_store,
        ACTOR,
        kind="signalling",
        result="pass",
        section="S2",
        inspected_on=ON,
    )
    # Still restricted: the safety finding is open.
    assert line.show_section(line_store, "S2")["status"] == "restricted"
    infra.close_finding(line_store, ACTOR, finding["id"], closure="wire renewed", on=ON)
    infra.record_inspection(
        line_store,
        ACTOR,
        kind="signalling",
        result="pass",
        section="S2",
        inspected_on=ON,
    )
    assert line.show_section(line_store, "S2")["status"] == "open"
    with pytest.raises(ConflictError):
        infra.close_finding(line_store, ACTOR, finding["id"], closure="again", on=ON)


def test_inspection_validation(line_store: Store) -> None:
    with pytest.raises(ValidationError):  # both targets
        infra.record_inspection(
            line_store,
            ACTOR,
            kind="track",
            result="pass",
            section="S1",
            station="ALP",
            inspected_on=ON,
        )
    with pytest.raises(ValidationError):  # neither
        infra.record_inspection(
            line_store, ACTOR, kind="track", result="pass", inspected_on=ON
        )
    with pytest.raises(ValidationError):
        infra.record_inspection(
            line_store,
            ACTOR,
            kind="bridges",
            result="pass",
            section="S1",
            inspected_on=ON,
        )
    with pytest.raises(ValidationError):  # next due not after inspection
        infra.record_inspection(
            line_store,
            ACTOR,
            kind="track",
            result="pass",
            section="S1",
            inspected_on=ON,
            next_due=ON,
        )
    station_view = infra.record_inspection(
        line_store,
        ACTOR,
        kind="structure",
        result="pass",
        station="ALP",
        inspected_on=ON,
    )
    assert station_view["target_kind"] == "station"
    assert station_view["next_due"] == "2025-06-01"  # 365-day structure cycle
    assert len(infra.list_inspections(line_store, kind="structure")) == 1
    assert infra.show_inspection(line_store, station_view["id"])["result"] == "pass"


def test_due_inspections(line_store: Store) -> None:
    due = infra.due_inspections(line_store, on=ON)
    # 2 sections x 5 kinds, none inspected yet.
    assert len(due) == 10
    assert all(d["last_inspected"] is None for d in due)
    infra.record_inspection(
        line_store,
        ACTOR,
        kind="track",
        result="pass",
        section="S1",
        inspected_on=date(2024, 1, 1),
    )
    due = infra.due_inspections(line_store, on=ON)
    track_s1 = [d for d in due if d["target"] == "S1" and d["kind"] == "track"]
    assert track_s1 and track_s1[0]["overdue_days"] > 0
    infra.record_inspection(
        line_store,
        ACTOR,
        kind="track",
        result="pass",
        section="S1",
        inspected_on=ON,
    )
    due = infra.due_inspections(line_store, on=ON)
    assert not [d for d in due if d["target"] == "S1" and d["kind"] == "track"]


def _service(line_store: Store) -> None:
    add_steam(line_store)
    stock.add_vehicle(
        line_store,
        ACTOR,
        number="C1",
        kind="carriage",
        seats=40,
        weight_kg=24000,
        length_m=17,
        brake_type="vacuum",
        exam_due=date(2024, 12, 1),
    )
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    stock.set_vehicle_status(line_store, ACTOR, "C1", "operational", on=ON)
    trains.create_formation(
        line_store, ACTOR, code="F1", purpose="passenger", locomotive="7802"
    )
    trains.add_vehicle_to_formation(line_store, ACTOR, "F1", "C1")
    trains.set_formation_status(line_store, ACTOR, "F1", "ready", on=ON)
    trains.plan_service(
        line_store,
        ACTOR,
        code="2A10",
        service_date=ON,
        formation_ref="F1",
        from_station="ALP",
        to_station="CIN",
        depart_min=600,
        arrive_min=700,
    )


def test_possession_conflicts_with_trains(line_store: Store) -> None:
    _service(line_store)
    # The through train traverses S2 even though it starts at ALP.
    with pytest.raises(ConflictError, match="2A10"):
        infra.plan_possession(
            line_store,
            ACTOR,
            section="S2",
            on=ON,
            starts_min=630,
            ends_min=660,
            reason="rail renewal",
        )
    ok = infra.plan_possession(
        line_store,
        ACTOR,
        section="S2",
        on=ON,
        starts_min=720,
        ends_min=900,
        reason="rail renewal",
    )
    assert ok["duration_min"] == 180
    with pytest.raises(ConflictError, match="possession"):
        infra.plan_possession(
            line_store,
            ACTOR,
            section="S2",
            on=ON,
            starts_min=800,
            ends_min=1000,
            reason="overlapping gang",
        )
    # A different section at the same time is fine.
    infra.plan_possession(
        line_store,
        ACTOR,
        section="S1",
        on=ON,
        starts_min=720,
        ends_min=900,
        reason="vegetation clearance",
    )
    with pytest.raises(ValidationError):
        infra.plan_possession(
            line_store,
            ACTOR,
            section="S1",
            on=ON,
            starts_min=900,
            ends_min=900,
            reason="zero length",
        )


def test_possession_lifecycle(line_store: Store) -> None:
    view = infra.plan_possession(
        line_store,
        ACTOR,
        section="S1",
        on=ON,
        starts_min=60,
        ends_min=300,
        reason="ballast tamping",
    )
    with pytest.raises(TransitionError):  # planned cannot complete directly
        infra.set_possession_status(line_store, ACTOR, view["id"], "completed")
    infra.set_possession_status(line_store, ACTOR, view["id"], "active")
    done = infra.set_possession_status(line_store, ACTOR, view["id"], "completed")
    assert done["status"] == "completed"
    assert len(infra.list_possessions(line_store, on=ON)) == 1
    assert infra.list_possessions(line_store, status="planned") == []
    with pytest.raises(ValidationError):
        infra.list_possessions(line_store, status="bogus")


def test_findings_and_report(line_store: Store) -> None:
    view = infra.record_inspection(
        line_store,
        ACTOR,
        kind="vegetation",
        result="advisory",
        section="S1",
        inspected_on=date(2024, 1, 1),
    )
    infra.add_finding(
        line_store, ACTOR, view["id"], title="buddleia in the cess", severity="minor"
    )
    infra.add_finding(
        line_store, ACTOR, view["id"], title="tree overhanging", severity="major"
    )
    overdue = infra.list_findings(line_store, overdue_on=ON)
    assert len(overdue) == 2
    report = infra.infrastructure_report(line_store, on=ON)
    assert report["open_findings"] == {"minor": 1, "major": 1, "safety": 0}
    assert report["overdue_findings"] == 2
    assert report["inspections_due"] == 9  # S1 vegetation not yet due
    with pytest.raises(ValidationError):
        infra.list_findings(line_store, severity="huge")
    with pytest.raises(ValidationError):
        infra.add_finding(line_store, ACTOR, view["id"], title="x", severity="huge")
