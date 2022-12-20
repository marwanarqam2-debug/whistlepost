from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_stock import add_carriage, add_steam

from whistlepost import ftr, maintenance, stock
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_shed(store: Store) -> None:
    add_steam(store, name="Bradley Manor")
    stock.set_locomotive_status(store, ACTOR, "7802", "operational", on=ON)
    add_carriage(store)
    stock.set_vehicle_status(store, ACTOR, "M123", "operational", on=ON)
    qualified(store, "FT01", "fitter")
    qualified(store, "DR01", "driver")


def ok_items(kind: str) -> dict[str, str]:
    return {item: "ok" for item in ftr.checklist_for(kind)}


def exam(store: Store, **kw: object) -> dict:
    args: dict = {
        "examiner_ref": "FT01",
        "items": ok_items("steam"),
        "locomotive_ref": "7802",
        "on": ON,
    }
    args.update(kw)
    return ftr.record_exam(store, ACTOR, **args)  # type: ignore[arg-type]


def test_clean_daily_pass_covers_the_day_only(line_store: Store) -> None:
    setup_shed(line_store)
    assert ftr.check_ftr(line_store, locomotive_ref="7802", on=ON)["covered"] is False
    view = exam(line_store)
    assert view["code"] == "FTR0001"
    assert view["result"] == "pass"
    assert view["valid_until"] == ON.isoformat()
    assert ftr.check_ftr(line_store, locomotive_ref="7802", on=ON)["covered"]
    tomorrow = ftr.check_ftr(
        line_store, locomotive_ref="7802", on=ON + timedelta(days=1)
    )
    assert tomorrow["covered"] is False
    assert any("expired" in p for p in tomorrow["problems"])


def test_weekly_exam_covers_seven_days(line_store: Store) -> None:
    setup_shed(line_store)
    view = exam(line_store, exam_type="weekly")
    assert view["valid_until"] == (ON + timedelta(days=6)).isoformat()
    assert ftr.check_ftr(
        line_store, locomotive_ref="7802", on=ON + timedelta(days=6)
    )["covered"]
    assert not ftr.check_ftr(
        line_store, locomotive_ref="7802", on=ON + timedelta(days=7)
    )["covered"]


def test_attention_is_conditional_and_listed(line_store: Store) -> None:
    setup_shed(line_store)
    items = ok_items("steam")
    items["lamps"] = "attention"
    view = exam(
        line_store, items=items, item_notes={"lamps": "one lamp glass cracked"}
    )
    assert view["result"] == "conditional"
    assert view["attention_items"] == ["lamps"]
    assert view["defect_id"] is None
    assert ftr.check_ftr(line_store, locomotive_ref="7802", on=ON)["covered"]


def test_safety_failure_raises_safety_defect_and_stops_loco(
    line_store: Store,
) -> None:
    setup_shed(line_store)
    items = ok_items("steam")
    items["brakes"] = "fail"
    view = exam(
        line_store, items=items, item_notes={"brakes": "vacuum will not hold"}
    )
    assert view["result"] == "fail"
    assert view["failed_items"] == ["brakes"]
    defect = maintenance.show_defect(line_store, view["defect_id"])
    assert defect["severity"] == "safety"
    assert "FTR0001" in defect["title"]
    loco = stock.show_locomotive(line_store, "7802", on=ON)
    assert loco["status"] == "maintenance"  # safety defect rule
    check = ftr.check_ftr(line_store, locomotive_ref="7802", on=ON)
    assert check["covered"] is False
    assert any("failed" in p for p in check["problems"])
    # A later pass the same day restores cover.
    exam(line_store, exam_min=11 * 60)
    assert ftr.check_ftr(line_store, locomotive_ref="7802", on=ON)["covered"]


def test_non_safety_failure_is_major_defect(line_store: Store) -> None:
    setup_shed(line_store)
    items = ok_items("carriage")
    items["heating"] = "fail"
    view = ftr.record_exam(
        line_store,
        ACTOR,
        examiner_ref="FT01",
        items=items,
        item_notes={"heating": "steam heat valve seized"},
        vehicle_ref="M123",
        on=ON,
    )
    assert view["result"] == "fail"
    assert maintenance.show_defect(line_store, view["defect_id"])["severity"] == (
        "major"
    )
    assert stock.show_vehicle(line_store, "M123", on=ON)["status"] == "operational"


def test_checklist_is_walked_whole(line_store: Store) -> None:
    setup_shed(line_store)
    items = ok_items("steam")
    del items["whistle"]
    with pytest.raises(ValidationError):
        exam(line_store, items=items)
    items = ok_items("steam")
    items["flux_capacitor"] = "ok"
    with pytest.raises(ValidationError):
        exam(line_store, items=items)
    items = ok_items("steam")
    items["lamps"] = "attention"
    with pytest.raises(ValidationError):  # non-ok needs a note
        exam(line_store, items=items)
    items["lamps"] = "maybe"
    with pytest.raises(ValidationError):
        exam(line_store, items=items, item_notes={"lamps": "unsure"})


def test_only_fitters_sign(line_store: Store) -> None:
    setup_shed(line_store)
    with pytest.raises(ConflictError):
        exam(line_store, examiner_ref="DR01")
    qualified(line_store, "FT02", "fitter", expires=date(2026, 6, 1))
    with pytest.raises(ConflictError):  # competency expired
        exam(line_store, examiner_ref="FT02")


def test_asset_and_type_validation(line_store: Store) -> None:
    setup_shed(line_store)
    with pytest.raises(ValidationError):
        exam(line_store, vehicle_ref="M123")
    with pytest.raises(ValidationError):
        exam(line_store, exam_type="monthly")
    stock.set_vehicle_status(line_store, ACTOR, "M123", "withdrawn", on=ON)
    with pytest.raises(ConflictError):
        ftr.record_exam(
            line_store,
            ACTOR,
            examiner_ref="FT01",
            items=ok_items("carriage"),
            vehicle_ref="M123",
            on=ON,
        )


def test_due_list_and_report(line_store: Store) -> None:
    setup_shed(line_store)
    due = ftr.ftr_due(line_store, on=ON)
    assert {row["asset"] for row in due} == {"7802", "M123"}
    exam(line_store)
    due = ftr.ftr_due(line_store, on=ON)
    assert [row["asset"] for row in due] == ["M123"]
    items = ok_items("carriage")
    items["doors"] = "fail"
    items["lights"] = "attention"
    ftr.record_exam(
        line_store,
        ACTOR,
        examiner_ref="FT01",
        items=items,
        item_notes={"doors": "door will not latch", "lights": "two bulbs out"},
        vehicle_ref="M123",
        on=ON,
    )
    report = ftr.ftr_report(line_store, from_date=ON, to_date=ON)
    assert report["exams"] == 2
    assert report["pass"] == 1 and report["fail"] == 1
    assert report["pass_rate_percent"] == 50.0
    assert report["failed_items"] == {"doors": 1}
    assert report["attention_items"] == {"lights": 1}
    assert len(ftr.list_exams(line_store, result="fail")) == 1
    assert len(ftr.list_exams(line_store, on=ON)) == 2
    with pytest.raises(ValidationError):
        ftr.ftr_report(line_store, from_date=ON, to_date=date(2026, 6, 1))
    with pytest.raises(ValidationError):
        ftr.list_exams(line_store, result="scrapped")
