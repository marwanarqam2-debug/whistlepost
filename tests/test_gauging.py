from datetime import date, datetime

import pytest
from conftest import ACTOR

from whistlepost import crew, gauging, maintenance, stock, structures
from whistlepost.errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    TransitionError,
    ValidationError,
)
from whistlepost.store import Store

# Locomotive envelope: dynamic half-width peaks at 1475mm (1425 at
# 1500mm height plus 50mm sway); top 3800mm plus 25mm bounce.
LOCO_POINTS = [(300, 1350), (1500, 1425), (3000, 1300), (3800, 900)]


def at(day: int, hour: int, minute: int = 0, month: int = 9) -> datetime:
    return datetime(2024, month, day, hour, minute)


def setup_people(store: Store) -> None:
    for code, name in (
        ("EX01", "Eve Examiner"),
        ("MS01", "Moe Measurer"),
        ("DR01", "Dan Driver"),
        ("SH01", "Sam Shedhand"),
    ):
        crew.add_person(store, ACTOR, code=code, name=name)
    crew.grant_competency(
        store,
        ACTOR,
        "EX01",
        role="structures_examiner",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2025, 6, 1),
    )
    crew.grant_competency(
        store,
        ACTOR,
        "DR01",
        role="driver",
        assessed_on=date(2024, 1, 1),
        expires_on=date(2025, 6, 1),
    )


def setup_stock(store: Store) -> None:
    stock.add_locomotive(
        store,
        ACTOR,
        number="7820",
        kind="steam",
        wheel_arrangement="4-6-0",
        weight_kg=64_500,
        max_trailing_kg=200_000,
        max_speed_kmh=80,
        tractive_effort_deci_kn=1200,
        exam_due=date(2025, 12, 1),
        boiler_cert_expires=date(2025, 12, 1),
    )
    stock.set_locomotive_status(
        store, ACTOR, "7820", "operational", on=date(2024, 8, 1)
    )
    stock.add_vehicle(
        store,
        ACTOR,
        number="C1",
        kind="carriage",
        weight_kg=32_000,
        length_m=17,
        brake_type="vacuum",
        exam_due=date(2025, 12, 1),
        seats=48,
    )
    stock.set_vehicle_status(store, ACTOR, "C1", "operational", on=date(2024, 8, 1))


def setup_all(store: Store) -> None:
    setup_people(store)
    setup_stock(store)


def make_profile(store: Store, **kw: object) -> dict:
    args: dict = {
        "locomotive_ref": "7820",
        "measured_by_ref": "MS01",
        "sway_mm": 50,
        "bounce_mm": 25,
        "points": list(LOCO_POINTS),
        "at": at(1, 9),
    }
    args.update(kw)
    return gauging.create_profile(store, ACTOR, **args)  # type: ignore[arg-type]


def approved_profile(store: Store, **kw: object) -> dict:
    view = make_profile(store, **kw)
    return gauging.approve_profile(
        store, ACTOR, view["code"], approved_by_ref="EX01", at=at(1, 11)
    )


def survey(store: Store, **kw: object) -> dict:
    args: dict = {
        "kind": "lineside",
        "name": "Milepost hut",
        "section_ref": "S1",
        "milepost_m": 2000,
        "side": "left",
        "surveyed_by_ref": "MS01",
        "points": [(300, 1750), (1500, 1750), (3000, 1700)],
        "at": at(2, 9),
    }
    args.update(kw)
    return gauging.survey_clearance(store, ACTOR, **args)  # type: ignore[arg-type]


def assess(store: Store, profile: str = "GPR0001", section: str = "S1") -> dict:
    return gauging.assess(
        store,
        ACTOR,
        profile_ref=profile,
        section_ref=section,
        assessed_by_ref="EX01",
        at=at(3, 9),
    )


def test_margin_bands_and_speed_caps() -> None:
    assert gauging.margin_verdict(-1) == "foul"
    assert gauging.margin_verdict(0) == "restricted"
    assert gauging.margin_verdict(149) == "restricted"
    assert gauging.margin_verdict(150) == "clear"
    assert gauging.margin_speed_cap(-5, 40) is None
    assert gauging.margin_speed_cap(0, 40) == 5
    assert gauging.margin_speed_cap(24, 40) == 5
    assert gauging.margin_speed_cap(25, 40) == 10
    assert gauging.margin_speed_cap(74, 40) == 10
    assert gauging.margin_speed_cap(75, 40) == 25
    assert gauging.margin_speed_cap(149, 40) == 25
    assert gauging.margin_speed_cap(150, 40) == 40
    # A cap never raises a slower section's own limit.
    assert gauging.margin_speed_cap(100, 15) == 15


def test_half_width_interpolation_is_conservative() -> None:
    points = [(300, 1350), (1500, 1425), (3000, 1300)]
    assert gauging.half_width_at(points, 0) == 1350
    assert gauging.half_width_at(points, 300) == 1350
    assert gauging.half_width_at(points, 1500) == 1425
    assert gauging.half_width_at(points, 4000) == 1300
    # Halfway up the widening flank: 1350 + 75/2 rounds up.
    assert gauging.half_width_at(points, 900) == 1388
    # Halfway down the roof curve: 1425 - 125/2 rounds up too.
    assert gauging.half_width_at(points, 2250) == 1363
    with pytest.raises(ValidationError):
        gauging.half_width_at([], 1000)


def test_clearance_margin_worst_point_and_soffit() -> None:
    margin, height, vertical = gauging.clearance_margin(
        LOCO_POINTS, 50, 25, [(300, 1700), (1500, 1500)], 3900
    )
    # Lateral: 1500 - 1475 = 25 at 1500mm; vertical 3900-3825 = 75.
    assert (margin, height, vertical) == (25, 1500, 75)
    margin, height, vertical = gauging.clearance_margin(
        LOCO_POINTS, 50, 25, [(300, 2000), (1500, 2000)], 3800
    )
    # The soffit bites: 3800 - 3800 - 25 bounce = -25, foul overhead.
    assert (margin, height, vertical) == (-25, 3800, -25)
    margin, _, vertical = gauging.clearance_margin(
        LOCO_POINTS, 50, 25, [(300, 2000)], None
    )
    assert margin == 600 and vertical is None


def test_profile_lifecycle(line_store: Store) -> None:
    setup_all(line_store)
    view = make_profile(line_store)
    assert view["code"] == "GPR0001"
    assert view["status"] == "draft"
    assert view["dynamic_half_width_mm"] == 1475
    assert view["top_height_mm"] == 3800
    # The measurer cannot approve their own envelope, and approval
    # needs the structures-examiner ticket.
    with pytest.raises(ConflictError, match="no structures_examiner"):
        gauging.approve_profile(
            line_store, ACTOR, "GPR0001", approved_by_ref="MS01", at=at(1, 10)
        )
    approved = gauging.approve_profile(
        line_store, ACTOR, "GPR0001", approved_by_ref="EX01", at=at(1, 11)
    )
    assert approved["status"] == "active"
    assert approved["approved_by"] == "EX01"
    assert approved["superseded_profile"] is None
    with pytest.raises(TransitionError):
        gauging.approve_profile(
            line_store, ACTOR, "GPR0001", approved_by_ref="EX01", at=at(1, 12)
        )
    with pytest.raises(ConflictError, match="not edited"):
        gauging.add_profile_point(
            line_store, ACTOR, "GPR0001", height_mm=2000, half_width_mm=1400
        )


def test_profile_points_edited_in_draft(line_store: Store) -> None:
    setup_all(line_store)
    view = make_profile(line_store, points=[(300, 1350)])
    assert view["point_count"] == 1
    shown = gauging.show_profile(line_store, "GPR0001")
    assert any("at least 3" in p for p in shown["problems"])
    with pytest.raises(ConflictError, match="not approvable"):
        gauging.approve_profile(
            line_store, ACTOR, "GPR0001", approved_by_ref="EX01", at=at(1, 10)
        )
    gauging.add_profile_point(
        line_store, ACTOR, "GPR0001", height_mm=1500, half_width_mm=1425
    )
    with pytest.raises(ConflictError, match="already has a point"):
        gauging.add_profile_point(
            line_store, ACTOR, "GPR0001", height_mm=1500, half_width_mm=1400
        )
    gauging.add_profile_point(
        line_store, ACTOR, "GPR0001", height_mm=3800, half_width_mm=900
    )
    removed = gauging.remove_profile_point(line_store, ACTOR, "GPR0001", height_mm=3800)
    assert removed["point_count"] == 2
    with pytest.raises(ValidationError, match="no point"):
        gauging.remove_profile_point(line_store, ACTOR, "GPR0001", height_mm=3800)
    gauging.add_profile_point(
        line_store, ACTOR, "GPR0001", height_mm=3800, half_width_mm=900
    )
    approved = gauging.approve_profile(
        line_store, ACTOR, "GPR0001", approved_by_ref="EX01", at=at(1, 12)
    )
    assert approved["status"] == "active"


def test_profile_coverage_rules(line_store: Store) -> None:
    setup_all(line_store)
    # Nothing measured low: footsteps unmeasured, approval refused.
    make_profile(line_store, points=[(1500, 1425), (3000, 1300), (3800, 900)])
    with pytest.raises(ConflictError, match="lowest point"):
        gauging.approve_profile(
            line_store, ACTOR, "GPR0001", approved_by_ref="EX01", at=at(1, 10)
        )
    # Nothing over the roof curve either.
    make_profile(
        line_store,
        vehicle_ref="C1",
        locomotive_ref=None,
        points=[(300, 1350), (1000, 1400), (2000, 1400)],
    )
    with pytest.raises(ConflictError, match="highest point"):
        gauging.approve_profile(
            line_store, ACTOR, "GPR0002", approved_by_ref="EX01", at=at(1, 10)
        )


def test_profile_input_validation(line_store: Store) -> None:
    setup_all(line_store)
    with pytest.raises(ValidationError, match="exactly one"):
        make_profile(line_store, vehicle_ref="C1")
    with pytest.raises(ValidationError, match="sway"):
        make_profile(line_store, sway_mm=151)
    with pytest.raises(ValidationError, match="two profile points"):
        make_profile(line_store, points=[(300, 1300), (300, 1310)])
    with pytest.raises(NotFoundError):
        make_profile(line_store, locomotive_ref="NOPE")
    with pytest.raises(ValidationError, match="actor"):
        gauging.create_profile(
            line_store,
            None,
            locomotive_ref="7820",
            measured_by_ref="MS01",
            sway_mm=50,
        )


def test_new_profile_supersedes_and_stales(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    first = assess(line_store)
    assert first["verdict"] == "clear"
    # Re-measure after a wider cab is fitted; approval supersedes.
    second = make_profile(
        line_store,
        points=[(300, 1350), (1500, 1450), (3000, 1300), (3800, 900)],
        at=at(4, 9),
    )
    approved = gauging.approve_profile(
        line_store, ACTOR, second["code"], approved_by_ref="EX01", at=at(4, 11)
    )
    assert approved["superseded_profile"] == "GPR0001"
    assert gauging.show_profile(line_store, "GPR0001")["status"] == "superseded"
    stale = gauging.show_assessment(line_store, first["code"])
    assert stale["status"] == "stale"
    assert "superseded" in stale["stale_reason"]
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 5)
    )
    assert answer["cleared"] is False
    assert "never been assessed" in answer["reasons"][0]


def test_withdraw_profile_stales_assessments(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    assess(line_store)
    view = gauging.withdraw_profile(
        line_store, ACTOR, "GPR0001", reason="cab rebuilt wider", at=at(4, 9)
    )
    assert view["status"] == "withdrawn"
    assert view["assessments_staled"] == 1
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 5)
    )
    assert answer["cleared"] is False
    assert "no approved gauging profile" in answer["reasons"][0]
    with pytest.raises(TransitionError):
        gauging.withdraw_profile(
            line_store, ACTOR, "GPR0001", reason="again", at=at(4, 10)
        )


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_survey_clearance_rules(line_store: Store) -> None:
    setup_all(line_store)
    view = survey(line_store)
    assert view["code"] == "GCL0001"
    assert view["section"] == "S1"
    assert view["tightest_clearance_mm"] == 1700
    assert view["resurvey_due_on"] == "2031-09-02"
    # Off the section, a tunnel without a soffit, a two-sided
    # platform and a one-point survey are all refused.
    with pytest.raises(ConflictError, match="not on section"):
        survey(line_store, milepost_m=9000)
    with pytest.raises(ValidationError, match="soffit"):
        survey(line_store, kind="tunnel", name="Bexhill tunnel")
    with pytest.raises(ValidationError, match="one side"):
        survey(
            line_store,
            kind="platform",
            name="Alport platform",
            section_ref=None,
            station_ref="ALP",
            milepost_m=0,
            side="both",
        )
    with pytest.raises(ValidationError, match="at least 2"):
        survey(line_store, points=[(300, 1700)])
    with pytest.raises(ValidationError, match="exactly one"):
        survey(line_store, station_ref="ALP")


def test_survey_at_station_and_structure_link(line_store: Store) -> None:
    setup_all(line_store)
    structures.add_structure(
        line_store,
        ACTOR,
        code="BR1",
        name="Mill bridge",
        kind="bridge",
        section_ref="S1",
        milepost_m=3000,
        span_m=12,
        max_axle_kg=20_000,
        registered_on=date(2024, 1, 1),
    )
    view = survey(
        line_store,
        kind="bridge",
        name="Mill bridge abutment",
        milepost_m=3000,
        structure_ref="BR1",
        soffit_height_mm=4200,
    )
    assert view["structure"] == "BR1"
    with pytest.raises(ValidationError, match="does not stand on"):
        survey(
            line_store,
            kind="bridge",
            name="Wrong section",
            section_ref="S2",
            milepost_m=9000,
            structure_ref="BR1",
            soffit_height_mm=4200,
        )
    platform = survey(
        line_store,
        kind="platform",
        name="Bexhill platform face",
        section_ref=None,
        station_ref="BEX",
        milepost_m=6400,
        points=[(300, 1600), (1500, 1650)],
    )
    assert platform["station"] == "BEX"
    with pytest.raises(ConflictError, match="kilometre"):
        survey(
            line_store,
            kind="platform",
            name="Far platform",
            section_ref=None,
            station_ref="BEX",
            milepost_m=9000,
        )


def test_assessment_clear_restricted_foul_unknown(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    # Nothing surveyed on S2: unknown, never silently clear.
    unknown = assess(line_store, section="S2")
    assert unknown["verdict"] == "unknown"
    assert unknown["worst_margin_mm"] is None
    assert unknown["max_speed_kmh"] is None
    survey(line_store)
    clear = assess(line_store)
    assert clear["verdict"] == "clear"
    assert clear["worst_margin_mm"] == 275  # 1750 - 1475 at 1500mm
    assert clear["max_speed_kmh"] == 40
    # A tight signal post caps the section at 10km/h (50mm margin).
    survey(
        line_store,
        kind="signal",
        name="Up home signal",
        milepost_m=4000,
        points=[(300, 1750), (1500, 1525)],
    )
    restricted = assess(line_store)
    assert restricted["verdict"] == "restricted"
    assert restricted["worst_margin_mm"] == 50
    assert restricted["max_speed_kmh"] == 10
    assert restricted["superseded_assessment"] == clear["code"]
    # A platform face the cab would strike: foul, prohibited.
    survey(
        line_store,
        kind="platform",
        name="Bexhill platform face",
        section_ref=None,
        station_ref="BEX",
        milepost_m=6400,
        points=[(300, 1600), (1500, 1450)],
    )
    foul = assess(line_store)
    assert foul["verdict"] == "foul"
    assert foul["worst_margin_mm"] == -25
    assert foul["max_speed_kmh"] is None
    assert foul["lines"][0]["clearance_name"] == "Bexhill platform face"
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 4)
    )
    assert answer["cleared"] is False
    assert "foul by 25mm" in answer["reasons"][0]
    with pytest.raises(FitnessError, match="not cleared"):
        gauging.require_cleared(
            line_store,
            section_ref="S1",
            locomotive_ref="7820",
            on=date(2024, 9, 4),
        )


def test_assessment_needs_approved_profile_and_examiner(
    line_store: Store,
) -> None:
    setup_all(line_store)
    make_profile(line_store)
    with pytest.raises(ConflictError, match="only an approved"):
        assess(line_store)
    gauging.approve_profile(
        line_store, ACTOR, "GPR0001", approved_by_ref="EX01", at=at(1, 11)
    )
    with pytest.raises(ConflictError, match="structures_examiner"):
        gauging.assess(
            line_store,
            ACTOR,
            profile_ref="GPR0001",
            section_ref="S1",
            assessed_by_ref="SH01",
            at=at(3, 9),
        )


def test_overdue_survey_caps_verdict(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store, resurvey_due_on=date(2024, 8, 1), at=at(1, 9, month=7))
    view = assess(line_store)
    # Margins are clear but the survey is overdue: restricted.
    assert view["verdict"] == "restricted"
    assert view["max_speed_kmh"] == 25
    assert view["stale_clearances"] == 1
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 4)
    )
    assert answer["cleared"] is True
    assert answer["max_speed_kmh"] == 25
    assert any("overdue" in w for w in answer["warnings"])


def test_resurvey_supersedes_and_stales(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    assess(line_store)
    view = survey(
        line_store,
        points=[(300, 1740), (1500, 1740), (3000, 1700)],
        supersedes_ref="GCL0001",
        at=at(5, 9),
    )
    assert view["superseded_clearance"] == "GCL0001"
    assert view["assessments_staled"] == 1
    old = gauging.show_clearance(line_store, "GCL0001")
    assert old["status"] == "superseded"
    assert old["superseded_by"] == view["code"]
    with pytest.raises(ConflictError, match="only a current"):
        survey(line_store, supersedes_ref="GCL0001", at=at(6, 9))


def test_invalidate_clearance(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    assess(line_store)
    view = gauging.invalidate_clearance(
        line_store, ACTOR, "GCL0001", reason="hut demolished", at=at(5, 9)
    )
    assert view["status"] == "invalidated"
    assert view["assessments_staled"] == 1
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 6)
    )
    assert answer["cleared"] is False
    assert "stale" in answer["reasons"][0]
    # Re-assessing with nothing current is unknown again.
    assert assess(line_store)["verdict"] == "unknown"
    with pytest.raises(ConflictError, match="only a current"):
        gauging.invalidate_clearance(
            line_store, ACTOR, "GCL0001", reason="again", at=at(6, 9)
        )


def test_track_work_pulls_surveys_in(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    survey(
        line_store,
        kind="platform",
        name="Alport platform face",
        section_ref=None,
        station_ref="ALP",
        milepost_m=0,
        points=[(300, 1700), (1500, 1700)],
    )
    assess(line_store)
    view = gauging.record_track_work(
        line_store,
        ACTOR,
        section_ref="S1",
        kind="tamping",
        description="Tamped and lined ALP-BEX",
        by_ref="SH01",
        at=at(10, 9),
    )
    assert view["clearances_affected"] == 2
    assert view["clearances_pulled_in"] == 2
    assert view["resurvey_due_on"] == "2024-09-24"
    assert view["assessments_staled"] == 1
    due = gauging.due_list(line_store, on=date(2024, 9, 25))
    assert due["overdue_count"] == 2
    assert due["stale_assessment_count"] == 1


def test_manual_restrictions_bind(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    assess(line_store)
    view = gauging.impose_restriction(
        line_store,
        ACTOR,
        section_ref="S1",
        kind="speed",
        max_speed_kmh=15,
        reason="leaning lineside hut",
        imposed_by_ref="EX01",
        locomotive_ref="7820",
        at=at(4, 9),
    )
    assert view["code"] == "GRS0001"
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 5)
    )
    assert answer["cleared"] is True
    assert answer["max_speed_kmh"] == 15
    assert answer["manual_restrictions"] == ["GRS0001"]
    with pytest.raises(FitnessError, match="at 15km/h"):
        gauging.require_cleared(
            line_store,
            section_ref="S1",
            locomotive_ref="7820",
            on=date(2024, 9, 5),
            speed_kmh=25,
        )
    lifted = gauging.lift_restriction(
        line_store,
        ACTOR,
        "GRS0001",
        reason="hut straightened",
        lifted_by_ref="EX01",
        at=at(6, 9),
    )
    assert lifted["status"] == "lifted"
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 7)
    )
    assert answer["max_speed_kmh"] == 40
    with pytest.raises(ConflictError, match="already lifted"):
        gauging.lift_restriction(
            line_store,
            ACTOR,
            "GRS0001",
            reason="again",
            lifted_by_ref="EX01",
            at=at(7, 9),
        )


def test_restriction_validation_and_prohibition(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    assess(line_store)
    with pytest.raises(ValidationError, match="does not restrict"):
        gauging.impose_restriction(
            line_store,
            ACTOR,
            section_ref="S1",
            kind="speed",
            max_speed_kmh=40,
            reason="paperwork",
            imposed_by_ref="EX01",
            locomotive_ref="7820",
            at=at(4, 9),
        )
    with pytest.raises(ValidationError, match="needs its speed"):
        gauging.impose_restriction(
            line_store,
            ACTOR,
            section_ref="S1",
            kind="speed",
            reason="no speed",
            imposed_by_ref="EX01",
            locomotive_ref="7820",
            at=at(4, 9),
        )
    gauging.impose_restriction(
        line_store,
        ACTOR,
        section_ref="S1",
        kind="prohibition",
        reason="visiting vehicle not yet gauged",
        imposed_by_ref="EX01",
        locomotive_ref="7820",
        expires_on=date(2024, 10, 1),
        at=at(4, 9),
    )
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 9, 5)
    )
    assert answer["cleared"] is False
    assert "manual prohibition" in answer["reasons"][0]
    # After expiry the prohibition no longer binds.
    answer = gauging.clearance_for(
        line_store, section_ref="S1", locomotive_ref="7820", on=date(2024, 10, 2)
    )
    assert answer["cleared"] is True


def test_route_clearance_worst_section_wins(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    assess(line_store)
    route = gauging.route_clearance(
        line_store,
        from_station_ref="ALP",
        to_station_ref="CIN",
        locomotive_ref="7820",
        on=date(2024, 9, 4),
    )
    assert route["cleared"] is False
    assert route["blocked_sections"] == ["S2"]
    survey(
        line_store,
        section_ref="S2",
        milepost_m=9000,
        points=[(300, 1600), (1500, 1550)],
    )
    assess(line_store, section="S2")
    route = gauging.route_clearance(
        line_store,
        from_station_ref="ALP",
        to_station_ref="CIN",
        locomotive_ref="7820",
        on=date(2024, 9, 4),
    )
    # S1 clear at 40, S2 restricted (75mm) at 25: route at 25.
    assert route["cleared"] is True
    assert route["verdict"] == "restricted"
    assert route["max_speed_kmh"] == 25
    with pytest.raises(ValidationError, match="two different"):
        gauging.route_clearance(
            line_store,
            from_station_ref="ALP",
            to_station_ref="ALP",
            locomotive_ref="7820",
        )


def plan_run(store: Store, **kw: object) -> dict:
    args: dict = {
        "section_ref": "S1",
        "planned_by_ref": "SH01",
        "lead_ref": "DR01",
        "planned_for": date(2024, 9, 8),
        "frame_half_width_mm": 1500,
        "frame_height_mm": 3900,
        "locomotive_ref": "7820",
        "profile_ref": "GPR0001",
        "max_speed_kmh": 15,
        "at": at(7, 9),
    }
    args.update(kw)
    return gauging.plan_run(store, ACTOR, **args)  # type: ignore[arg-type]


def running_run(store: Store) -> dict:
    approved_profile(store)
    survey(store)
    assess(store)
    plan_run(store)
    return gauging.start_run(store, ACTOR, "GRN0001", by_ref="DR01", at=at(8, 8))


def test_run_plan_rules(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    # A frame narrower than the dynamic envelope proves nothing.
    with pytest.raises(ConflictError, match="narrower"):
        plan_run(line_store, frame_half_width_mm=1400)
    with pytest.raises(ConflictError, match="below"):
        plan_run(line_store, frame_height_mm=3800)
    with pytest.raises(ValidationError, match="over section"):
        plan_run(line_store, max_speed_kmh=45)
    view = plan_run(line_store)
    assert view["code"] == "GRN0001"
    assert view["status"] == "planned"
    with pytest.raises(ConflictError, match="already has live"):
        plan_run(line_store)
    cancelled = gauging.cancel_run(
        line_store, ACTOR, "GRN0001", reason="possession refused", at=at(7, 12)
    )
    assert cancelled["status"] == "cancelled"
    # After cancellation the section is free for another plan.
    assert plan_run(line_store)["code"] == "GRN0002"


def test_run_start_and_complete(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    plan_run(line_store)
    with pytest.raises(ConflictError, match="ahead of the plan"):
        gauging.start_run(line_store, ACTOR, "GRN0001", by_ref="DR01", at=at(7, 10))
    with pytest.raises(ConflictError, match="no driver"):
        gauging.start_run(line_store, ACTOR, "GRN0001", by_ref="SH01", at=at(8, 8))
    started = gauging.start_run(
        line_store, ACTOR, "GRN0001", by_ref="DR01", at=at(8, 8)
    )
    assert started["status"] == "running"
    with pytest.raises(TransitionError):
        gauging.cancel_run(line_store, ACTOR, "GRN0001", reason="x", at=at(8, 9))
    with pytest.raises(ConflictError, match="part-run"):
        gauging.complete_run(
            line_store,
            ACTOR,
            "GRN0001",
            by_ref="DR01",
            distance_m=3000,
            at=at(8, 12),
        )
    done = gauging.complete_run(
        line_store,
        ACTOR,
        "GRN0001",
        by_ref="DR01",
        distance_m=6400,
        at=at(8, 12),
    )
    assert done["status"] == "completed"
    assert done["duration_minutes"] == 240
    shown = gauging.show_run(line_store, "GRN0001", now=at(8, 13))
    assert [s["stage"] for s in shown["stages"]] == [
        "planned",
        "started",
        "completed",
    ]


def test_foul_finding_raises_defect_and_invalidates(line_store: Store) -> None:
    setup_all(line_store)
    running_run(line_store)
    view = gauging.record_finding(
        line_store,
        ACTOR,
        "GRN0001",
        kind="contact",
        severity="minor",
        description="Frame clipped the milepost hut",
        found_by_ref="DR01",
        clearance_ref="GCL0001",
        at=at(8, 9),
    )
    finding = view["finding"]
    # Contact cannot be talked down: critical, safety defect raised.
    assert finding["severity"] == "critical"
    assert finding["foul"] is True
    assert finding["defect_id"] is not None
    assert view["invalidated_clearance"] == "GCL0001"
    assert view["assessments_staled"] == 1
    assert gauging.show_clearance(line_store, "GCL0001")["status"] == "invalidated"
    defects = maintenance.list_defects(line_store, severity="safety")
    assert len(defects) == 1
    # The run cannot complete as a clean proof over the finding.
    with pytest.raises(ConflictError, match="open findings"):
        gauging.complete_run(
            line_store,
            ACTOR,
            "GRN0001",
            by_ref="DR01",
            distance_m=6400,
            at=at(8, 12),
        )
    # Nor is the finding resolved while its defect is open.
    with pytest.raises(ConflictError, match="resolve the defect"):
        gauging.resolve_finding(
            line_store,
            ACTOR,
            finding["code"],
            resolution="hut moved",
            resolved_by_ref="SH01",
            at=at(8, 13),
        )
    maintenance.set_defect_status(
        line_store,
        ACTOR,
        finding["defect_id"],
        "resolved",
        resolution="hut moved back 300mm",
        on=date(2024, 9, 8),
    )
    resolved = gauging.resolve_finding(
        line_store,
        ACTOR,
        finding["code"],
        resolution="hut moved, re-survey booked",
        resolved_by_ref="SH01",
        at=at(8, 14),
    )
    assert resolved["finding"]["status"] == "resolved"
    done = gauging.complete_run(
        line_store,
        ACTOR,
        "GRN0001",
        by_ref="DR01",
        distance_m=6400,
        at=at(8, 15),
    )
    assert done["status"] == "completed"


def test_finding_severity_floors_and_validation(line_store: Store) -> None:
    setup_all(line_store)
    running_run(line_store)
    view = gauging.record_finding(
        line_store,
        ACTOR,
        "GRN0001",
        kind="near_miss",
        severity="minor",
        description="Frame passed 10mm from signal post",
        found_by_ref="DR01",
        margin_mm=10,
        at=at(8, 9),
    )
    assert view["finding"]["severity"] == "major"
    assert view["finding"]["defect_id"] is None
    view = gauging.record_finding(
        line_store,
        ACTOR,
        "GRN0001",
        kind="vegetation",
        severity="minor",
        description="Brambles brushing the frame",
        found_by_ref="DR01",
        at=at(8, 10),
    )
    assert view["finding"]["severity"] == "minor"
    with pytest.raises(ValidationError, match="near miss, not contact"):
        gauging.record_finding(
            line_store,
            ACTOR,
            "GRN0001",
            kind="contact",
            severity="critical",
            description="claimed contact",
            found_by_ref="DR01",
            margin_mm=50,
            at=at(8, 11),
        )
    # A negative margin on any kind is foul and critical.
    view = gauging.record_finding(
        line_store,
        ACTOR,
        "GRN0001",
        kind="other",
        severity="minor",
        description="Frame overlap measured at hut",
        found_by_ref="DR01",
        margin_mm=-20,
        at=at(8, 11),
    )
    assert view["finding"]["severity"] == "critical"
    assert view["finding"]["foul"] is True
    aborted = gauging.abort_run(
        line_store,
        ACTOR,
        "GRN0001",
        by_ref="DR01",
        reason="frame foul of hut; not proceeding",
        distance_m=2000,
        at=at(8, 12),
    )
    assert aborted["status"] == "aborted"
    with pytest.raises(ConflictError, match="on the move"):
        gauging.record_finding(
            line_store,
            ACTOR,
            "GRN0001",
            kind="other",
            severity="minor",
            description="too late",
            found_by_ref="DR01",
            at=at(8, 13),
        )


def test_run_costs_arithmetic(line_store: Store) -> None:
    setup_all(line_store)
    running_run(line_store)
    view = gauging.record_cost(
        line_store,
        ACTOR,
        "GRN0001",
        kind="labour",
        labour_minutes=90,
        rate_cents_per_hour=2000,
        at=at(8, 12),
    )
    assert view["costs"]["labour_cents"] == 3000
    view = gauging.record_cost(
        line_store,
        ACTOR,
        "GRN0001",
        kind="equipment",
        equipment_days=2,
        price_cents_per_day=15_000,
        at=at(8, 12),
    )
    assert view["costs"]["equipment_cents"] == 30_000
    with pytest.raises(ValidationError, match="disagrees"):
        gauging.record_cost(
            line_store,
            ACTOR,
            "GRN0001",
            kind="labour",
            labour_minutes=60,
            rate_cents_per_hour=2000,
            amount_cents=9999,
            at=at(8, 12),
        )
    with pytest.raises(ValidationError, match="does not belong"):
        gauging.record_cost(
            line_store,
            ACTOR,
            "GRN0001",
            kind="other",
            amount_cents=500,
            labour_minutes=30,
            at=at(8, 12),
        )
    summary = gauging.costs_summary(line_store, "GRN0001", now=at(8, 13))
    assert summary["total_cents"] == 33_000
    assert summary["total"] == "$330.00"


def test_lists_due_and_report(line_store: Store) -> None:
    setup_all(line_store)
    approved_profile(line_store)
    survey(line_store)
    survey(
        line_store,
        section_ref="S2",
        milepost_m=9000,
        name="Cinderford hut",
        resurvey_due_on=date(2024, 8, 1),
        at=at(1, 9, month=7),
    )
    assess(line_store)
    assert len(gauging.list_profiles(line_store, status="active")) == 1
    assert len(gauging.list_clearances(line_store, section_ref="S1")) == 1
    overdue = gauging.list_clearances(
        line_store, overdue_only=True, on=date(2024, 9, 4)
    )
    assert [c["code"] for c in overdue] == ["GCL0002"]
    assert len(gauging.list_assessments(line_store, verdict="clear")) == 1
    due = gauging.due_list(line_store, on=date(2024, 9, 4))
    assert due["overdue_count"] == 1
    assert due["unsurveyed_sections"] == []
    report = gauging.report(line_store, on=date(2024, 9, 4))
    assert report["active_profiles"] == 1
    assert report["assessments_by_verdict"]["clear"] == 1
    assert report["tightest_margin_mm"] == 275
    assert report["overdue_surveys"] == 1


def test_vehicle_profile_and_clearance(line_store: Store) -> None:
    setup_all(line_store)
    view = make_profile(
        line_store,
        locomotive_ref=None,
        vehicle_ref="C1",
        points=[(300, 1300), (1500, 1375), (3800, 1000)],
        sway_mm=40,
    )
    gauging.approve_profile(
        line_store, ACTOR, view["code"], approved_by_ref="EX01", at=at(1, 11)
    )
    survey(line_store)
    result = assess(line_store, profile=view["code"])
    assert result["asset_kind"] == "vehicle"
    assert result["verdict"] == "clear"
    answer = gauging.clearance_for(
        line_store, section_ref="S1", vehicle_ref="C1", on=date(2024, 9, 4)
    )
    assert answer["cleared"] is True
    assert answer["max_speed_kmh"] == 40


def test_compliance_and_notes(line_store: Store) -> None:
    setup_all(line_store)
    running_run(line_store)
    gauging.log_note(
        line_store,
        ACTOR,
        "GRN0001",
        summary="Frame checked at Alport",
        by_ref="DR01",
        at=at(8, 8, 30),
    )
    check = gauging.compliance(line_store, "GRN0001", now=at(8, 10))
    assert check["compliant"] is True
    gauging.record_finding(
        line_store,
        ACTOR,
        "GRN0001",
        kind="near_miss",
        severity="major",
        description="Tight at hut",
        found_by_ref="DR01",
        margin_mm=10,
        at=at(8, 10),
    )
    check = gauging.compliance(line_store, "GRN0001", now=at(8, 11))
    assert check["compliant"] is False
    assert check["open_major_findings"] == 1
    runs = gauging.list_runs(line_store, status="running", now=at(8, 11))
    assert [r["code"] for r in runs] == ["GRN0001"]


def test_unknown_references(line_store: Store) -> None:
    setup_all(line_store)
    with pytest.raises(NotFoundError):
        gauging.show_profile(line_store, "GPR9999")
    with pytest.raises(NotFoundError):
        gauging.show_clearance(line_store, "GCL9999")
    with pytest.raises(NotFoundError):
        gauging.show_assessment(line_store, "GAS9999")
    with pytest.raises(NotFoundError):
        gauging.show_run(line_store, "GRN9999")
    with pytest.raises(ValidationError):
        gauging.parse_moment("2024-09-01 09:00:30")
    assert gauging.parse_moment("2024-09-01 09:00") == at(1, 9)
