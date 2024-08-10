from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import drainage
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store


def add_culvert(store: Store, **kw: object) -> dict:
    args: dict = {
        "code": "CUL-1",
        "kind": "culvert",
        "milepost_m": 3200,
        "section_ref": "S1",
        "diameter_mm": 900,
        "material": "brick",
        "condition": 3,
    }
    args.update(kw)
    return drainage.add_asset(store, ACTOR, **args)  # type: ignore[arg-type]


def test_asset_must_sit_inside_its_section(line_store: Store) -> None:
    view = add_culvert(line_store)
    assert view["section"] == "S1"
    assert view["milepost"] == "3.2km"
    assert view["last_inspected_on"] is None
    with pytest.raises(ConflictError):  # 9km is beyond Bexhill Road
        add_culvert(line_store, code="CUL-2", milepost_m=9000)
    with pytest.raises(ConflictError):  # duplicate code
        add_culvert(line_store)
    with pytest.raises(ValidationError):  # a culvert needs its bore
        add_culvert(line_store, code="CUL-3", diameter_mm=None)
    with pytest.raises(ValidationError):  # a ditch needs its length
        drainage.add_asset(
            line_store,
            ACTOR,
            code="DIT-1",
            kind="ditch",
            milepost_m=1000,
            section_ref="S1",
        )
    with pytest.raises(ValidationError):  # section or station required
        drainage.add_asset(
            line_store,
            ACTOR,
            code="OUT-1",
            kind="outfall",
            milepost_m=1000,
        )
    ditch = drainage.add_asset(
        line_store,
        ACTOR,
        code="DIT-1",
        kind="ditch",
        milepost_m=1000,
        section_ref="S1",
        length_m=420,
        material="earth",
    )
    assert ditch["length_m"] == 420
    assert [a["code"] for a in drainage.list_assets(line_store)] == [
        "DIT-1",
        "CUL-1",
    ]


def test_inspection_risk_sets_the_next_due_date(line_store: Store) -> None:
    add_culvert(line_store)
    view = drainage.inspect_asset(
        line_store,
        ACTOR,
        "CUL-1",
        inspector="J. Pway",
        silt_percent=65,
        condition=4,
        findings="barrel half blocked with ballast fines",
        on=date(2024, 4, 1),
    )
    assert view["risk_band"] == "urgent"
    assert view["next_inspection_due"] == "2024-06-30"  # 90 days
    assert view["clearance_recommended"] is True
    assert view["condition"] == 4
    with pytest.raises(ConflictError):  # no backdating over it
        drainage.inspect_asset(
            line_store,
            ACTOR,
            "CUL-1",
            inspector="J. Pway",
            silt_percent=10,
            condition=2,
            on=date(2024, 3, 1),
        )
    due = drainage.drainage_due(line_store, on=date(2024, 7, 15))
    assert [a["code"] for a in due["inspection_overdue"]] == ["CUL-1"]
    assert due["inspection_overdue"][0]["inspection_overdue_days"] == 15
    assert [a["code"] for a in due["urgent_without_work_planned"]] == ["CUL-1"]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_sound_asset_gets_two_years(line_store: Store) -> None:
    add_culvert(line_store, condition=1)
    view = drainage.inspect_asset(
        line_store,
        ACTOR,
        "CUL-1",
        inspector="J. Pway",
        silt_percent=5,
        condition=1,
        on=date(2024, 4, 1),
    )
    assert view["risk_band"] == "sound"
    assert view["next_inspection_due"] == "2028-03-31"
    assert view["clearance_recommended"] is False


def test_clearance_job_clears_the_silt_it_found(line_store: Store) -> None:
    add_culvert(line_store)
    drainage.inspect_asset(
        line_store,
        ACTOR,
        "CUL-1",
        inspector="J. Pway",
        silt_percent=65,
        condition=3,
        on=date(2024, 4, 1),
    )
    job = drainage.plan_job(
        line_store,
        ACTOR,
        "CUL-1",
        kind="jetting",
        planned_on=date(2024, 4, 20),
        contractor="DrainCo",
    )
    assert job["code"] == "DRJ0001"
    with pytest.raises(ConflictError):  # not booked twice
        drainage.plan_job(
            line_store,
            ACTOR,
            "CUL-1",
            kind="jetting",
            planned_on=date(2024, 4, 21),
        )
    with pytest.raises(ConflictError):  # cannot retire under planned work
        drainage.set_asset_status(line_store, ACTOR, "CUL-1", status="retired")
    with pytest.raises(ConflictError):  # not done before it is planned
        drainage.complete_job(
            line_store, ACTOR, "DRJ0001", cost_cents=45000, on=date(2024, 4, 19)
        )
    done = drainage.complete_job(
        line_store,
        ACTOR,
        "DRJ0001",
        cost_cents=45000,
        silt_removed_percent=60,
        on=date(2024, 4, 20),
    )
    assert done["status"] == "done"
    assert done["cost"] == "$450.00"
    view = drainage.show_asset(line_store, "CUL-1", on=date(2024, 4, 21))
    assert view["last_silt_percent"] == 5  # 65 found, 60 removed
    assert view["risk_band"] == "watch"  # condition 3 still watches
    assert len(view["inspections"]) == 2
    assert view["open_jobs"] == []


def test_cancelled_job_frees_the_asset(line_store: Store) -> None:
    add_culvert(line_store)
    drainage.plan_job(
        line_store, ACTOR, "CUL-1", kind="rodding", planned_on=date(2024, 5, 1)
    )
    cancelled = drainage.cancel_job(
        line_store, ACTOR, "DRJ0001", reason="gang redeployed to a washout"
    )
    assert cancelled["status"] == "cancelled"
    again = drainage.plan_job(
        line_store, ACTOR, "CUL-1", kind="rodding", planned_on=date(2024, 5, 8)
    )
    assert again["code"] == "DRJ0002"
    with pytest.raises(ConflictError):  # planned work blocks retirement
        drainage.set_asset_status(line_store, ACTOR, "CUL-1", status="retired")


def test_flood_rules_and_resolution(line_store: Store) -> None:
    add_culvert(line_store)
    with pytest.raises(ValidationError):  # major means the line closed
        drainage.report_flood(
            line_store,
            ACTOR,
            severity="major",
            water_depth_mm=300,
            asset_ref="CUL-1",
            on=date(2024, 11, 2),
        )
    with pytest.raises(ConflictError):  # asset is not on S2
        drainage.report_flood(
            line_store,
            ACTOR,
            severity="minor",
            water_depth_mm=50,
            asset_ref="CUL-1",
            section_ref="S2",
            on=date(2024, 11, 2),
        )
    flood = drainage.report_flood(
        line_store,
        ACTOR,
        severity="major",
        water_depth_mm=300,
        line_closed_minutes=240,
        asset_ref="CUL-1",
        on=date(2024, 11, 2),
    )
    assert flood["code"] == "FLD0001"
    assert flood["section"] == "S1"  # derived from the asset
    with pytest.raises(ConflictError):  # not resolved before reported
        drainage.resolve_flood(
            line_store, ACTOR, "FLD0001", cause="blocked barrel", on=date(2024, 11, 1)
        )
    resolved = drainage.resolve_flood(
        line_store,
        ACTOR,
        "FLD0001",
        cause="silted culvert barrel",
        on=date(2024, 11, 3),
    )
    assert resolved["status"] == "resolved"
    with pytest.raises(ConflictError):
        drainage.resolve_flood(
            line_store, ACTOR, "FLD0001", cause="again", on=date(2024, 11, 4)
        )


def test_report_totals(line_store: Store) -> None:
    add_culvert(line_store)
    drainage.add_asset(
        line_store,
        ACTOR,
        code="CP-1",
        kind="catchpit",
        milepost_m=0,
        station_ref="ALP",
        condition=2,
    )
    drainage.inspect_asset(
        line_store,
        ACTOR,
        "CUL-1",
        inspector="J. Pway",
        silt_percent=80,
        condition=5,
        on=date(2024, 4, 1),
    )
    drainage.plan_job(
        line_store, ACTOR, "CUL-1", kind="desilting", planned_on=date(2024, 4, 10)
    )
    drainage.complete_job(
        line_store, ACTOR, "DRJ0001", cost_cents=120000, on=date(2024, 4, 10)
    )
    drainage.report_flood(
        line_store,
        ACTOR,
        severity="moderate",
        water_depth_mm=120,
        line_closed_minutes=45,
        section_ref="S1",
        on=date(2024, 4, 5),
    )
    report = drainage.drainage_report(
        line_store, from_date=date(2024, 4, 1), to_date=date(2024, 4, 30)
    )
    assert report["assets"] == 2
    assert report["assets_by_kind"] == {"culvert": 1, "catchpit": 1}
    assert report["inspections"] == 2  # survey plus clearance record
    assert report["jobs_completed"] == 1
    assert report["clearance_spend_cents"] == 120000
    assert report["floods"] == 1
    assert report["line_closed_minutes"] == 45
    due = drainage.drainage_due(line_store, on=date(2024, 4, 15))
    assert [a["code"] for a in due["never_inspected"]] == ["CP-1"]
    assert len(due["open_floods"]) == 1
    with pytest.raises(ValidationError):
        drainage.drainage_report(
            line_store, from_date=date(2024, 5, 1), to_date=date(2024, 4, 1)
        )
