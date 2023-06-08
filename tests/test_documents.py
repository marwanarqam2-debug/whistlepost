from datetime import date, timedelta

import pytest
from conftest import ACTOR
from test_crew import qualified

from whistlepost import crew, documents
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)


def people(store: Store) -> None:
    qualified(store, "OW01", "station_master")
    qualified(store, "DR01", "driver")
    qualified(store, "DR02", "driver")
    qualified(store, "GD01", "guard")


def rule_book(store: Store, *, with_people: bool = True) -> dict:
    if with_people:
        people(store)
    return documents.create_document(
        store,
        ACTOR,
        title="Rule Book",
        kind="rule_book",
        owner_ref="OW01",
        audience_roles=["driver", "guard"],
        review_months=12,
    )


def published(store: Store) -> dict:
    rule_book(store)
    documents.draft_version(
        store, ACTOR, "DOC0001", summary="First issue", author_ref="OW01"
    )
    return documents.approve_version(
        store,
        ACTOR,
        "DOC0001",
        approver_ref="DR01",
        effective_on=ON,
        on=ON,
    )


def test_create_validates_kind_roles_and_title(line_store: Store) -> None:
    people(line_store)
    with pytest.raises(ValidationError, match="kind"):
        documents.create_document(
            line_store,
            ACTOR,
            title="X",
            kind="leaflet",
            owner_ref="OW01",
            audience_roles=["driver"],
        )
    with pytest.raises(ValidationError, match="audience"):
        documents.create_document(
            line_store,
            ACTOR,
            title="X",
            kind="rule_book",
            owner_ref="OW01",
            audience_roles=[],
        )
    with pytest.raises(ValidationError, match="unknown audience"):
        documents.create_document(
            line_store,
            ACTOR,
            title="X",
            kind="rule_book",
            owner_ref="OW01",
            audience_roles=["pilot"],
        )
    view = rule_book(line_store, with_people=False)
    assert view["code"] == "DOC0001"
    assert view["audience_roles"] == ["driver", "guard"]
    assert view["current_version"] is None
    with pytest.raises(ConflictError, match="already carries"):
        documents.create_document(
            line_store,
            ACTOR,
            title="rule book",
            kind="safety_policy",
            owner_ref="OW01",
            audience_roles=["driver"],
        )


def test_draft_approve_supersede_cycle(line_store: Store) -> None:
    view = published(line_store)
    assert view["current_version"] == 1
    assert view["review_due_on"] == "2027-06-06"
    assert view["required_acknowledgements"] == 3
    assert view["outstanding"] == ["DR01", "DR02", "GD01"]
    documents.draft_version(
        line_store,
        ACTOR,
        "DOC0001",
        summary="Token working clarified",
        author_ref="OW01",
    )
    with pytest.raises(ConflictError, match="already in draft"):
        documents.draft_version(
            line_store,
            ACTOR,
            "DOC0001",
            summary="Another",
            author_ref="OW01",
        )
    with pytest.raises(ConflictError, match="own author"):
        documents.approve_version(
            line_store,
            ACTOR,
            "DOC0001",
            approver_ref="OW01",
            effective_on=ON + timedelta(days=30),
            on=ON,
        )
    with pytest.raises(ValidationError, match="before the issue"):
        documents.approve_version(
            line_store,
            ACTOR,
            "DOC0001",
            approver_ref="DR01",
            effective_on=ON - timedelta(days=1),
            on=ON,
        )
    view = documents.approve_version(
        line_store,
        ACTOR,
        "DOC0001",
        approver_ref="DR01",
        effective_on=ON + timedelta(days=30),
        on=ON,
    )
    assert view["current_version"] == 2
    statuses = {v["version_no"]: v["status"] for v in view["versions"]}
    assert statuses == {1: "superseded", 2: "current"}
    with pytest.raises(ConflictError, match="no draft"):
        documents.approve_version(
            line_store,
            ACTOR,
            "DOC0001",
            approver_ref="DR01",
            effective_on=ON,
            on=ON,
        )


def test_acknowledgement_rules_and_reset(line_store: Store) -> None:
    published(line_store)
    view = documents.acknowledge(line_store, ACTOR, "DOC0001", person_ref="DR01", on=ON)
    assert view["acknowledged"] == 1
    assert view["outstanding"] == ["DR02", "GD01"]
    with pytest.raises(ConflictError, match="already acknowledged"):
        documents.acknowledge(line_store, ACTOR, "DOC0001", person_ref="DR01", on=ON)
    # The owner holds no audience competency.
    with pytest.raises(ConflictError, match="no live competency"):
        documents.acknowledge(line_store, ACTOR, "DOC0001", person_ref="OW01", on=ON)
    # A new issue resets every signature.
    documents.draft_version(
        line_store, ACTOR, "DOC0001", summary="Second", author_ref="OW01"
    )
    documents.approve_version(
        line_store,
        ACTOR,
        "DOC0001",
        approver_ref="DR01",
        effective_on=ON + timedelta(days=10),
        on=ON,
    )
    with pytest.raises(ValidationError, match="not in effect"):
        documents.acknowledge(line_store, ACTOR, "DOC0001", person_ref="DR01", on=ON)
    view = documents.show(line_store, "DOC0001", on=ON + timedelta(days=10))
    assert view["acknowledged"] == 0
    assert view["outstanding"] == ["DR01", "DR02", "GD01"]


def test_expired_competency_and_suspension_drop_out(
    line_store: Store,
) -> None:
    published(line_store)
    crew.set_person_status(line_store, ACTOR, "DR02", "suspended")
    view = documents.show(line_store, "DOC0001", on=ON)
    assert view["outstanding"] == ["DR01", "GD01"]
    # After every competency expires nobody is required.
    view = documents.show(line_store, "DOC0001", on=date(2028, 1, 1))
    assert view["required_acknowledgements"] == 0
    assert view["review_overdue"] is True


def test_outstanding_due_and_report(line_store: Store) -> None:
    published(line_store)
    documents.create_document(
        line_store,
        ACTOR,
        title="Emergency Plan",
        kind="emergency_plan",
        owner_ref="OW01",
        audience_roles=["station_master"],
        review_months=6,
    )
    documents.acknowledge(line_store, ACTOR, "DOC0001", person_ref="GD01", on=ON)
    out = documents.outstanding(line_store, on=ON)
    assert out["count"] == 2
    assert out["people"] == ["DR01", "DR02"]
    due = documents.review_due(line_store, on=date(2027, 6, 20))
    assert due["overdue_count"] == 1
    assert due["due"][0]["document"] == "DOC0001"
    assert due["unpublished"][0]["document"] == "DOC0002"
    report = documents.compliance_report(line_store, on=ON)
    assert report["documents"] == 2
    assert report["published"] == 1
    assert report["unpublished"] == ["DOC0002"]
    assert report["compliance_percent"] == 33.3
    assert report["by_kind"] == {"rule_book": 1, "emergency_plan": 1}


def test_withdraw_and_lookup_errors(line_store: Store) -> None:
    published(line_store)
    view = documents.withdraw_document(
        line_store, ACTOR, "DOC0001", note="Replaced by national rules"
    )
    assert view["status"] == "withdrawn"
    with pytest.raises(ConflictError, match="already withdrawn"):
        documents.withdraw_document(line_store, ACTOR, "DOC0001", note="x")
    with pytest.raises(ConflictError, match="withdrawn"):
        documents.draft_version(
            line_store, ACTOR, "DOC0001", summary="x", author_ref="OW01"
        )
    with pytest.raises(NotFoundError):
        documents.show(line_store, "DOC9999")
    with pytest.raises(ValidationError, match="status"):
        documents.list_documents(line_store, status="archived")
    rows = documents.list_documents(line_store, kind="rule_book", on=ON)
    assert [row["code"] for row in rows] == ["DOC0001"]
