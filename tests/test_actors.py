"""Actor registry: bootstrap, roles and write enforcement."""

from __future__ import annotations

from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import actors, crew, line
from whistlepost.errors import AuthorizationError, ConflictError
from whistlepost.store import Store

ADMIN = "Ada Admin"
OPERATOR = "Ollie Operator"
VIEWER = "Vera Viewer"
ON = date(2026, 1, 5)


def _bootstrap(store: Store) -> dict:
    return actors.register_actor(store, ADMIN, name=ADMIN, role="admin", on=ON)


def test_empty_registry_keeps_old_behaviour(store: Store) -> None:
    assert actors.registry_open(store)
    station = line.add_station(
        store, "Anyone At All", code="ALP", name="Alport", milepost_m=0
    )
    assert station["code"] == "ALP"
    report = actors.actor_report(store, on=ON)
    assert report["enforced"] is False
    assert report["unregistered_history"] == [{"actor": "Anyone At All", "entries": 1}]


def test_first_actor_must_be_admin(store: Store) -> None:
    with pytest.raises(ConflictError, match="first registered actor"):
        actors.register_actor(store, OPERATOR, name=OPERATOR, role="operator")
    assert actors.registry_open(store)


def test_bootstrap_then_enforcement(store: Store) -> None:
    admin = _bootstrap(store)
    assert admin["code"] == "ACT0001"
    assert admin["events"][0]["kind"] == "registered"
    # An unregistered name can no longer write, and nothing is left
    # behind by the refused mutation.
    with pytest.raises(AuthorizationError, match="not a registered actor"):
        line.add_station(store, "Mallory", code="ALP", name="Alport", milepost_m=0)
    assert line.list_stations(store) == []
    # The admin can.
    line.add_station(store, ADMIN, code="ALP", name="Alport", milepost_m=0)
    assert [s["code"] for s in line.list_stations(store)] == ["ALP"]


def test_only_admins_manage_the_registry(store: Store) -> None:
    _bootstrap(store)
    actors.register_actor(store, ADMIN, name=OPERATOR, role="operator", on=ON)
    with pytest.raises(AuthorizationError, match="not an active admin"):
        actors.register_actor(store, OPERATOR, name=VIEWER, role="viewer")
    with pytest.raises(AuthorizationError, match="not an active admin"):
        actors.set_role(store, OPERATOR, "ACT0002", "admin")


def test_viewer_cannot_write(store: Store) -> None:
    _bootstrap(store)
    actors.register_actor(store, ADMIN, name=VIEWER, role="viewer", on=ON)
    with pytest.raises(AuthorizationError, match="viewer"):
        line.add_station(store, VIEWER, code="ALP", name="Alport", milepost_m=0)
    assert line.list_stations(store) == []


def test_duplicate_name_refused(store: Store) -> None:
    _bootstrap(store)
    with pytest.raises(ConflictError, match="already registered"):
        actors.register_actor(store, ADMIN, name=ADMIN, role="operator")


def test_suspend_and_reinstate(store: Store) -> None:
    _bootstrap(store)
    actors.register_actor(store, ADMIN, name=OPERATOR, role="operator", on=ON)
    with pytest.raises(ConflictError, match="needs a reason"):
        actors.set_status(store, ADMIN, "ACT0002", "suspended")
    suspended = actors.set_status(
        store, ADMIN, "ACT0002", "suspended", reason="left the railway", on=ON
    )
    assert suspended["status"] == "suspended"
    assert suspended["suspended_on"] == ON.isoformat()
    with pytest.raises(AuthorizationError, match="suspended"):
        line.add_station(store, OPERATOR, code="ALP", name="Alport", milepost_m=0)
    back = actors.set_status(store, ADMIN, "ACT0002", "active", on=ON)
    assert back["status"] == "active"
    assert back["suspended_on"] is None
    kinds = [event["kind"] for event in back["events"]]
    assert kinds == ["registered", "suspended", "reinstated"]


def test_last_admin_is_protected(store: Store) -> None:
    _bootstrap(store)
    with pytest.raises(ConflictError, match="last active admin"):
        actors.set_status(store, ADMIN, "ACT0001", "suspended", reason="tidying up")
    with pytest.raises(ConflictError, match="last active admin"):
        actors.set_role(store, ADMIN, "ACT0001", "operator")
    actors.register_actor(store, ADMIN, name=OPERATOR, role="admin", on=ON)
    demoted = actors.set_role(store, ADMIN, "ACT0001", "operator", on=ON)
    assert demoted["role"] == "operator"
    assert demoted["events"][-1]["from_role"] == "admin"


def test_person_link_and_report(store: Store) -> None:
    crew.add_person(store, ACTOR, code="ADA", name=ADMIN, joined_on=date(2020, 1, 1))
    actors.register_actor(
        store, ADMIN, name=ADMIN, role="admin", person_ref="ADA", on=ON
    )
    actors.register_actor(store, ADMIN, name=VIEWER, role="viewer", on=ON)
    shown = actors.show_actor(store, "ACT0001")
    assert shown["person"] == "ADA"
    assert shown["audit_entries"] >= 2
    report = actors.actor_report(store, on=date(2026, 6, 1))
    assert report["enforced"] is True
    assert report["active_admins"] == 1
    assert report["by_role"] == {"admin": 1, "operator": 0, "viewer": 1}
    # The viewer never wrote anything: dormant.  History from before
    # the registry names the conftest actor.
    assert [d["code"] for d in report["dormant"]] == ["ACT0002"]
    assert {"actor": ACTOR, "entries": 1} in report["unregistered_history"]
    listed = actors.list_actors(store, role="viewer")
    assert [row["code"] for row in listed] == ["ACT0002"]


def test_require_registry_policy_locks_an_empty_registry(store: Store) -> None:
    policy = actors.set_actor_policy(store, ADMIN, require_registry=True, on=ON)
    assert policy["require_registry"] is True
    assert policy["registered_actors"] == 0
    # Ordinary writes are refused while the registry is empty...
    with pytest.raises(AuthorizationError, match="requires a registered actor"):
        line.add_station(store, ADMIN, code="ALP", name="Alport", milepost_m=0)
    assert line.list_stations(store) == []
    # ...but the bootstrap registration is the way in.
    _bootstrap(store)
    line.add_station(store, ADMIN, code="ALP", name="Alport", milepost_m=0)
    assert [s["code"] for s in line.list_stations(store)] == ["ALP"]


def test_only_admins_change_the_policy_once_registered(store: Store) -> None:
    _bootstrap(store)
    actors.register_actor(store, ADMIN, name=OPERATOR, role="operator", on=ON)
    with pytest.raises(AuthorizationError, match="not an active admin"):
        actors.set_actor_policy(store, OPERATOR, require_registry=True, on=ON)
    policy = actors.set_actor_policy(store, ADMIN, require_registry=True, on=ON)
    assert policy["updated_by"] == ADMIN
    with pytest.raises(ConflictError, match="already requires"):
        actors.set_actor_policy(store, ADMIN, require_registry=True, on=ON)
    policy = actors.set_actor_policy(store, ADMIN, require_registry=False, on=ON)
    assert policy["require_registry"] is False
