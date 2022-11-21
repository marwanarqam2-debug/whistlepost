from datetime import date

import pytest
from conftest import ACTOR
from test_crew import qualified

from whistlepost import crossings
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def add(store: Store, **kw: object) -> dict:
    args: dict = {
        "code": "LC1",
        "name": "Mill Lane",
        "section_ref": "S1",
        "milepost_m": 3200,
        "road_name": "Mill Lane",
        "commissioned_on": date(2026, 1, 1),
    }
    args.update(kw)
    return crossings.add_crossing(store, ACTOR, **args)  # type: ignore[arg-type]


def test_add_validates_place_and_keeper(line_store: Store) -> None:
    view = add(line_store)
    assert view["status"] == "open"
    assert view["inspection_due_on"] == "2026-01-29"  # 28 days, automatic
    with pytest.raises(ValidationError):  # not on S1 (0..6400m)
        add(line_store, code="LC2", milepost_m=9000)
    with pytest.raises(ConflictError):  # duplicate code
        add(line_store)
    with pytest.raises(ValidationError):  # manned needs a keeper
        add(line_store, code="LC3", kind="manned")
    qualified(line_store, "DR01", "driver")
    with pytest.raises(ConflictError):  # driver is not competent here
        add(line_store, code="LC3", kind="manned", keeper_ref="DR01")
    qualified(line_store, "SG01", "signalman")
    manned = add(
        line_store,
        code="LC3",
        name="Station Gates",
        kind="manned",
        keeper_ref="SG01",
        milepost_m=100,
    )
    assert manned["keeper"] == "SG01"
    with pytest.raises(ValidationError):  # keeper on an automatic
        add(line_store, code="LC4", keeper_ref="SG01", milepost_m=200)
    with pytest.raises(ValidationError):
        add(line_store, code="LC5", kind="tunnel")
    with pytest.raises(NotFoundError):
        crossings.show_crossing(line_store, "LC99")


def test_fault_lifecycle(line_store: Store) -> None:
    add(line_store)
    qualified(line_store, "SG01", "signalman")
    qualified(line_store, "DR01", "driver")
    fault = crossings.report_fault(
        line_store,
        ACTOR,
        crossing_ref="LC1",
        category="barriers",
        severity="stop",
        description="barrier machine dead",
        reported_on=ON,
    )
    assert fault["code"] == "XFL0001"
    with pytest.raises(ConflictError):  # one open fault per category
        crossings.report_fault(
            line_store,
            ACTOR,
            crossing_ref="LC1",
            category="barriers",
            severity="caution",
            description="again",
            reported_on=ON,
        )
    check = crossings.section_check(line_store, "S1", on=ON)
    assert check["clear_to_run"] is False
    assert any("stop barriers" in p for p in check["problems"])
    with pytest.raises(ConflictError):  # stop fault: competent only
        crossings.clear_fault(
            line_store,
            ACTOR,
            fault_ref="XFL0001",
            cleared_by_ref="DR01",
            remedy="fixed it",
            cleared_on=ON,
        )
    with pytest.raises(ValidationError):  # not before reported
        crossings.clear_fault(
            line_store,
            ACTOR,
            fault_ref="XFL0001",
            cleared_by_ref="SG01",
            remedy="new motor",
            cleared_on=date(2026, 6, 1),
        )
    cleared = crossings.clear_fault(
        line_store,
        ACTOR,
        fault_ref="XFL0001",
        cleared_by_ref="SG01",
        remedy="new barrier motor fitted",
        cleared_on=date(2026, 6, 9),
    )
    assert cleared["days_open"] == 3
    with pytest.raises(ConflictError):  # already cleared
        crossings.clear_fault(
            line_store,
            ACTOR,
            fault_ref="XFL0001",
            cleared_by_ref="SG01",
            remedy="again",
            cleared_on=date(2026, 6, 10),
        )
    # A caution fault may be cleared by any active person.
    caution = crossings.report_fault(
        line_store,
        ACTOR,
        crossing_ref="LC1",
        category="sightlines",
        severity="caution",
        description="hedge overgrown",
        reported_on=ON,
    )
    done = crossings.clear_fault(
        line_store,
        ACTOR,
        fault_ref=caution["code"],
        cleared_by_ref="DR01",
        remedy="hedge cut back",
        cleared_on=date(2026, 6, 8),
    )
    assert done["status"] == "cleared"


def test_inspection_fail_closes_and_pass_reopens(
    line_store: Store,
) -> None:
    add(line_store)
    qualified(line_store, "SM01", "station_master")
    qualified(line_store, "DR01", "driver")
    with pytest.raises(ConflictError):  # inspector must be competent
        crossings.record_inspection(
            line_store,
            ACTOR,
            crossing_ref="LC1",
            inspector_ref="DR01",
            result="pass",
            inspected_on=ON,
        )
    with pytest.raises(ValidationError):  # fail needs notes
        crossings.record_inspection(
            line_store,
            ACTOR,
            crossing_ref="LC1",
            inspector_ref="SM01",
            result="fail",
            inspected_on=ON,
        )
    failed = crossings.record_inspection(
        line_store,
        ACTOR,
        crossing_ref="LC1",
        inspector_ref="SM01",
        result="fail",
        notes="decking rotten",
        inspected_on=ON,
    )
    assert failed["status"] == "closed"
    with pytest.raises(ConflictError):  # no paper reopening
        crossings.set_status(
            line_store, ACTOR, crossing_ref="LC1", status="open", on=ON
        )
    with pytest.raises(ConflictError):  # no faults on a closed crossing
        crossings.report_fault(
            line_store,
            ACTOR,
            crossing_ref="LC1",
            category="lights",
            severity="caution",
            description="lamp out",
            reported_on=ON,
        )
    passed = crossings.record_inspection(
        line_store,
        ACTOR,
        crossing_ref="LC1",
        inspector_ref="SM01",
        result="pass",
        inspected_on=date(2026, 6, 20),
    )
    assert passed["status"] == "open"
    assert passed["inspection_due_on"] == "2026-07-18"


def test_due_close_remove_and_report(line_store: Store) -> None:
    add(line_store)
    add(line_store, code="LC2", name="Footpath", kind="footpath", milepost_m=5000)
    due = crossings.due_inspections(line_store, on=date(2026, 2, 1))
    assert [d["code"] for d in due] == ["LC1"]  # footpath has 84 days
    assert due[0]["days_overdue"] == 3
    qualified(line_store, "SG01", "signalman")
    crossings.report_fault(
        line_store,
        ACTOR,
        crossing_ref="LC1",
        category="lights",
        severity="caution",
        description="lamp out",
        reported_on=date(2026, 2, 1),
    )
    with pytest.raises(ConflictError):  # open faults block removal
        crossings.set_status(
            line_store,
            ACTOR,
            crossing_ref="LC1",
            status="removed",
            reason="road closed",
        )
    crossings.set_status(
        line_store,
        ACTOR,
        crossing_ref="LC1",
        status="closed",
        reason="roadworks",
        on=date(2026, 2, 2),
    )
    reopened = crossings.set_status(
        line_store,
        ACTOR,
        crossing_ref="LC1",
        status="open",
        on=date(2026, 2, 3),
    )
    assert reopened["closed_reason"] is None
    report = crossings.crossings_report(
        line_store, from_date=date(2026, 1, 1), to_date=date(2026, 12, 31)
    )
    assert report["crossings"] == 2
    assert report["faults_reported"] == 1
    assert report["by_category"][0]["category"] == "lights"
    assert len(crossings.list_crossings(line_store, section_ref="S1")) == 2
    with pytest.raises(ValidationError):
        crossings.crossings_report(
            line_store,
            from_date=date(2026, 2, 1),
            to_date=date(2026, 1, 1),
        )
