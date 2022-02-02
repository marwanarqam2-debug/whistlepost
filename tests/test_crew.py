from datetime import date

import pytest
from conftest import ACTOR
from test_trains import ON, ready_passenger

from whistlepost import crew, trains
from whistlepost.errors import ConflictError, FitnessError, ValidationError
from whistlepost.store import Store

EXPIRES = date(2027, 6, 1)


def plan_train(
    store: Store,
    code: str = "2A01",
    depart: int = 600,
    arrive: int = 660,
    on: date = ON,
    kind: str = "timetabled",
) -> dict:
    return trains.plan_service(
        store,
        ACTOR,
        code=code,
        service_date=on,
        formation_ref="SET-A",
        from_station="ALP",
        to_station="CIN",
        depart_min=depart,
        arrive_min=arrive,
        kind=kind,
    )


def qualified(
    store: Store,
    code: str,
    role: str,
    *,
    sections=("S1", "S2"),
    expires: date = EXPIRES,
    **person_kw,
) -> None:
    crew.add_person(store, ACTOR, code=code, name=f"Person {code}", **person_kw)
    crew.grant_competency(
        store,
        ACTOR,
        code,
        role=role,
        assessed_on=date(2025, 1, 1),
        expires_on=expires,
    )
    for section in sections:
        crew.grant_route_knowledge(
            store, ACTOR, code, section_ref=section, expires_on=expires
        )


def test_person_lifecycle_and_papers(line_store: Store) -> None:
    view = crew.add_person(
        line_store,
        ACTOR,
        code="JD01",
        name="Jo Driver",
        kind="staff",
        home_station="ALP",
    )
    assert view["max_weekly_hours"] == 48
    assert view["home_station"] == "ALP"
    with pytest.raises(ConflictError):
        crew.add_person(line_store, ACTOR, code="JD01", name="Duplicate")
    with pytest.raises(ValidationError):
        crew.add_person(line_store, ACTOR, code="XX01", name="Bad", kind="agency")
    crew.grant_competency(
        line_store,
        ACTOR,
        "JD01",
        role="driver",
        assessed_on=date(2025, 1, 1),
        expires_on=EXPIRES,
    )
    with pytest.raises(ValidationError, match="extend"):
        crew.grant_competency(
            line_store,
            ACTOR,
            "JD01",
            role="driver",
            assessed_on=date(2026, 1, 1),
            expires_on=date(2027, 1, 1),
        )
    crew.grant_route_knowledge(
        line_store, ACTOR, "JD01", section_ref="S1", expires_on=date(2026, 7, 1)
    )
    view = crew.show_person(line_store, "JD01", on=ON)
    assert view["competencies"][0]["valid"] is True
    expiring = crew.expiring_competencies(line_store, within_days=60, on=ON)
    assert [e["item"] for e in expiring] == ["route:S1"]
    assert crew.list_people(line_store, kind="staff")[0]["code"] == "JD01"


def test_roster_complete_steam_passenger(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store)
    roster = crew.roster_for_service(line_store, "2A01", on=ON)
    assert roster["required_roles"] == ["driver", "fireman", "guard"]
    assert roster["complete"] is False
    assert roster["missing_roles"] == ["driver", "fireman", "guard"]
    qualified(line_store, "DR01", "driver")
    qualified(line_store, "FM01", "fireman")
    qualified(line_store, "GD01", "guard")
    crew.assign_crew(
        line_store, ACTOR, service_ref="2A01", person_ref="DR01", role="driver", on=ON
    )
    crew.assign_crew(
        line_store, ACTOR, service_ref="2A01", person_ref="FM01", role="fireman", on=ON
    )
    crew.assign_crew(
        line_store, ACTOR, service_ref="2A01", person_ref="GD01", role="guard", on=ON
    )
    roster = crew.roster_for_service(line_store, "2A01", on=ON)
    assert roster["complete"] is True
    assert len(crew.roster_for_person(line_store, "DR01")) == 1
    # Withdrawal reopens the gap; re-assigning the same person works.
    crew.withdraw_crew(line_store, ACTOR, service_ref="2A01", person_ref="GD01", on=ON)
    assert crew.roster_for_service(line_store, "2A01", on=ON)["missing_roles"] == [
        "guard"
    ]
    crew.assign_crew(
        line_store, ACTOR, service_ref="2A01", person_ref="GD01", role="guard", on=ON
    )
    assert crew.roster_for_service(line_store, "2A01", on=ON)["complete"] is True
    with pytest.raises(ConflictError, match="already rostered"):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A01",
            person_ref="GD01",
            role="ticket_inspector",
            on=ON,
        )


def test_roster_refusals(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store)
    # No competency at all.
    crew.add_person(line_store, ACTOR, code="NV01", name="Novice")
    with pytest.raises(FitnessError, match="no driver competency"):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A01",
            person_ref="NV01",
            role="driver",
            on=ON,
        )
    # Competency expired before the service date.
    qualified(line_store, "EX01", "driver", expires=date(2026, 6, 5))
    with pytest.raises(FitnessError, match="expired"):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A01",
            person_ref="EX01",
            role="driver",
            on=ON,
        )
    # Knows only half the route.
    qualified(line_store, "HK01", "driver", sections=("S1",))
    with pytest.raises(FitnessError, match="does not know section S2"):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A01",
            person_ref="HK01",
            role="driver",
            on=ON,
        )
    # Unavailable that day.
    qualified(line_store, "UN01", "driver")
    crew.add_unavailability(
        line_store, ACTOR, "UN01", from_date=ON, to_date=ON, reason="holiday"
    )
    with pytest.raises(FitnessError, match="unavailable"):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A01",
            person_ref="UN01",
            role="driver",
            on=ON,
        )
    # Suspended people cannot be rostered, and rostered people cannot
    # be suspended until withdrawn.
    qualified(line_store, "DR01", "driver")
    crew.assign_crew(
        line_store, ACTOR, service_ref="2A01", person_ref="DR01", role="driver", on=ON
    )
    with pytest.raises(ConflictError, match="rostered turns"):
        crew.set_person_status(line_store, ACTOR, "DR01", "suspended")


def test_rest_overlap_and_weekly_cap(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store, "2A01", 600, 660)
    # Return working the same evening: same formation, no section clash
    # because it starts after the first arrives.
    plan_train(line_store, "2A02", 700, 760)
    qualified(line_store, "DR01", "driver", max_weekly_hours=1)
    crew.assign_crew(
        line_store, ACTOR, service_ref="2A01", person_ref="DR01", role="driver", on=ON
    )
    # Second hour would breach the 1h weekly cap.
    with pytest.raises(FitnessError, match="cap"):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A02",
            person_ref="DR01",
            role="driver",
            on=ON,
        )
    # Early turn next day breaches 12h rest after a late finish.
    qualified(line_store, "DR02", "driver")
    plan_train(line_store, "2A03", 1200, 1260, on=date(2026, 6, 7))
    crew.assign_crew(
        line_store,
        ACTOR,
        service_ref="2A03",
        person_ref="DR02",
        role="driver",
        on=date(2026, 6, 7),
    )
    plan_train(line_store, "2A04", 420, 480, on=date(2026, 6, 8))
    with pytest.raises(FitnessError, match="rest"):
        crew.assign_crew(
            line_store,
            ACTOR,
            service_ref="2A04",
            person_ref="DR02",
            role="driver",
            on=date(2026, 6, 8),
        )


def test_empty_stock_needs_no_guard(line_store: Store) -> None:
    ready_passenger(line_store)
    plan_train(line_store, "5Z01", 480, 540, kind="empty")
    roster = crew.roster_for_service(line_store, "5Z01", on=ON)
    assert roster["required_roles"] == ["driver", "fireman"]
