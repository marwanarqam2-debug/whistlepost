from datetime import date

import pytest
from conftest import ACTOR
from test_crew import qualified
from test_stock import add_steam

from whistlepost import crew, steamings, stock, water
from whistlepost.errors import ConflictError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def setup_water(store: Store) -> None:
    crew.add_person(store, ACTOR, code="SM01", name="Sam Manager")
    water.add_column(
        store,
        ACTOR,
        code="ALP-WC",
        name="Alport column",
        station_ref="ALP",
        source="tank",
        flow_litres_per_min=900,
        tank_capacity_litres=20_000,
        dose_rate_ml_per_kl=250,
    )
    water.refill_tank(store, ACTOR, "ALP-WC", litres=15_000, on=ON, cost_cents=4_500)
    water.deliver_chemical(
        store,
        ACTOR,
        quantity_ml=20_000,
        cost_cents=18_000,
        supplier="BoilerCare",
        on=ON,
    )
    add_steam(store)


def sample(
    store: Store,
    *,
    hardness: int = 200,
    ph: int = 78,
    chloride: int = 60,
    on: date = ON,
    column: str = "ALP-WC",
) -> dict:
    return water.record_sample(
        store,
        ACTOR,
        column,
        sampled_by_ref="SM01",
        hardness_mg_l=hardness,
        ph_tenths=ph,
        chloride_mg_l=chloride,
        on=on,
    )


def test_sample_verdicts_and_fill_gating(line_store: Store) -> None:
    setup_water(line_store)
    assert water.sample_verdict(150, 78, 60) == "pass"
    assert water.sample_verdict(300, 78, 60) == "warn"
    assert water.sample_verdict(150, 64, 60) == "fail"
    assert water.sample_verdict(150, 78, 250) == "fail"
    # Never sampled: no fill.
    with pytest.raises(ConflictError, match="never been sampled"):
        water.fill_locomotive(
            line_store, ACTOR, "ALP-WC", locomotive_ref="7802", litres=2000, on=ON
        )
    view = sample(line_store, hardness=400)
    assert view["verdict"] == "fail"
    assert view["may_fill"] is False
    with pytest.raises(ConflictError, match="latest sample failed"):
        water.fill_locomotive(
            line_store, ACTOR, "ALP-WC", locomotive_ref="7802", litres=2000, on=ON
        )
    # A warning sample fills, at a dose scaled by hardness:
    # 4000l at 250ml/kl and 300mg/l -> 4000*250*300/200000 = 1500ml.
    sample(line_store, hardness=300, on=date(2026, 6, 7))
    fill = water.fill_locomotive(
        line_store,
        ACTOR,
        "ALP-WC",
        locomotive_ref="7802",
        litres=4000,
        on=date(2026, 6, 7),
    )
    assert fill["code"] == "WFL0001"
    assert fill["dose_ml"] == 1500
    assert fill["chemical_stock_ml"] == 18_500
    column = water.show_column(line_store, "ALP-WC", on=date(2026, 6, 7))
    assert column["tank_level_litres"] == 11_000
    assert column["litres_supplied"] == 4000
    # Stale sample blocks again.
    with pytest.raises(ConflictError, match="sample was due"):
        water.fill_locomotive(
            line_store,
            ACTOR,
            "ALP-WC",
            locomotive_ref="7802",
            litres=1000,
            on=date(2026, 8, 1),
        )
    due = water.due_list(line_store, on=date(2026, 8, 1))
    assert [c["code"] for c in due["sample_overdue"]] == ["ALP-WC"]


def test_tank_and_chemical_limits(line_store: Store) -> None:
    setup_water(line_store)
    sample(line_store)
    with pytest.raises(ConflictError, match="overflow"):
        water.refill_tank(line_store, ACTOR, "ALP-WC", litres=6000, on=ON)
    with pytest.raises(ConflictError, match="run it dry"):
        water.fill_locomotive(
            line_store, ACTOR, "ALP-WC", locomotive_ref="7802", litres=16_000, on=ON
        )
    water.waste_chemical(
        line_store, ACTOR, quantity_ml=19_900, reason="Drum split", on=ON
    )
    with pytest.raises(ConflictError, match="only 100ml"):
        water.waste_chemical(line_store, ACTOR, quantity_ml=200, reason="More", on=ON)
    # 2000l at base hardness needs 500ml; only 100ml left.
    with pytest.raises(ConflictError, match="needs 500ml"):
        water.fill_locomotive(
            line_store, ACTOR, "ALP-WC", locomotive_ref="7802", litres=2000, on=ON
        )
    chemical = water.chemical_view(line_store)
    assert chemical["stock_ml"] == 100
    assert chemical["low"] is True
    assert chemical["cost_per_litre_cents"] == 900


def test_column_rules_and_out_of_service(line_store: Store) -> None:
    setup_water(line_store)
    with pytest.raises(ConflictError, match="no water supply"):
        water.add_column(
            line_store,
            ACTOR,
            code="CIN-WC",
            name="Cinderford column",
            station_ref="CIN",
            source="mains",
            flow_litres_per_min=600,
        )
    with pytest.raises(ValidationError, match="tank capacity"):
        water.add_column(
            line_store,
            ACTOR,
            code="BEX-WC",
            name="Bexhill column",
            station_ref="BEX",
            source="tank",
            flow_litres_per_min=600,
        )
    sample(line_store)
    out = water.set_column_status(
        line_store,
        ACTOR,
        "ALP-WC",
        status="out_of_service",
        reason="Bag split",
        on=date(2026, 6, 10),
    )
    assert out["status"] == "out_of_service"
    with pytest.raises(ConflictError, match="out_of_service"):
        water.fill_locomotive(
            line_store,
            ACTOR,
            "ALP-WC",
            locomotive_ref="7802",
            litres=1000,
            on=date(2026, 6, 11),
        )
    # The pre-outage sample does not reopen it.
    with pytest.raises(ConflictError, match="fresh passing sample"):
        water.set_column_status(
            line_store,
            ACTOR,
            "ALP-WC",
            status="active",
            on=date(2026, 6, 12),
        )
    sample(line_store, on=date(2026, 6, 12))
    back = water.set_column_status(
        line_store, ACTOR, "ALP-WC", status="active", on=date(2026, 6, 12)
    )
    assert back["status"] == "active"
    assert back["may_fill"] is True
    # A tank with water in it is not decommissioned.
    with pytest.raises(ConflictError, match="still holds"):
        water.set_column_status(
            line_store, ACTOR, "ALP-WC", status="decommissioned", on=ON
        )


def test_fill_tied_to_steaming(line_store: Store) -> None:
    setup_water(line_store)
    sample(line_store)
    stock.set_locomotive_status(line_store, ACTOR, "7802", "operational", on=ON)
    qualified(line_store, "DR01", "driver")
    qualified(line_store, "FM01", "fireman")
    steamings.record_washout(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        washed_by_ref="SM01",
        washed_on=date(2026, 6, 1),
    )
    steaming = steamings.light_up(
        line_store,
        ACTOR,
        locomotive_ref="7802",
        driver_ref="DR01",
        fireman_ref="FM01",
        lit_up_min=6 * 60,
        on=ON,
    )
    fill = water.fill_locomotive(
        line_store,
        ACTOR,
        "ALP-WC",
        locomotive_ref="7802",
        litres=3000,
        steaming_ref=steaming["code"],
        on=ON,
    )
    assert fill["steaming"] == steaming["code"]
    with pytest.raises(ConflictError, match="not .* steaming|dated"):
        water.fill_locomotive(
            line_store,
            ACTOR,
            "ALP-WC",
            locomotive_ref="7802",
            litres=1000,
            steaming_ref=steaming["code"],
            on=date(2026, 6, 7),
        )
    report = water.report(line_store, on=ON)
    assert report["litres"] == 3000
    assert report["by_locomotive"]["7802"]["fills"] == 1
    assert [f["code"] for f in water.list_fills(line_store, locomotive_ref="7802")] == [
        "WFL0001"
    ]
    # Diesel takes no boiler water.
    stock.add_locomotive(
        line_store,
        ACTOR,
        number="D701",
        kind="diesel",
        wheel_arrangement="B",
        weight_kg=40000,
        max_trailing_kg=200000,
        max_speed_kmh=50,
        tractive_effort_deci_kn=600,
        exam_due=date(2026, 12, 1),
    )
    with pytest.raises(ConflictError, match="only steam"):
        water.fill_locomotive(
            line_store, ACTOR, "ALP-WC", locomotive_ref="D701", litres=1000, on=ON
        )
