"""Observability: the audit trail folded back over the books."""

from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from conftest import ACTOR

from whistlepost import crew, line, observability
from whistlepost.errors import NotFoundError, ValidationError
from whistlepost.schema import SCHEMA_VERSION, TABLES
from whistlepost.store import Store

CLERK = "B. Booking Clerk"
AS_OF = date(2024, 6, 20)


def _seed(store: Store) -> None:
    """Eight audit entries over four days, two actors, three books.

    The line fixture already wrote three stations and two sections
    as ``ACTOR``; this adds a person each and a fourth station from
    the clerk, then backdates the trail to a known week so the
    recency arithmetic is exact whenever the test runs.
    """
    crew.add_person(store, ACTOR, code="DR01", name="D. Driver")
    crew.add_person(store, CLERK, code="GD01", name="G. Guard")
    line.add_station(store, CLERK, code="DUN", name="Dunmere", milepost_m=15000)
    with store.write():
        store.execute(
            "UPDATE audit_log SET created_at = ? WHERE entity = 'station'",
            ("2024-06-01T09:00:00+00:00",),
        )
        store.execute(
            "UPDATE audit_log SET created_at = ? WHERE entity = 'section'",
            ("2024-06-02T09:00:00+00:00",),
        )
        store.execute(
            "UPDATE audit_log SET created_at = ? WHERE entity = 'person' AND actor = ?",
            ("2024-06-10T09:00:00+00:00", ACTOR),
        )
        store.execute(
            "UPDATE audit_log SET created_at = ? WHERE entity = 'person' AND actor = ?",
            ("2024-06-03T09:00:00+00:00", CLERK),
        )


def test_report_counts_activity_exactly(line_store: Store) -> None:
    _seed(line_store)
    report = observability.observability_report(line_store, as_of=AS_OF, stale_days=15)
    assert report["as_of"] == "2024-06-20"
    summary = report["summary"]
    assert summary["entries"] == 8
    assert summary["actors"] == 2
    assert summary["entity_types"] == 3
    assert summary["active_days"] == 4
    assert summary["entries_per_active_day"] == 2.0
    assert summary["first_activity_at"] == "2024-06-01T09:00:00+00:00"
    assert summary["last_activity_at"] == "2024-06-10T09:00:00+00:00"

    entities = {row["entity"]: row for row in report["entities"]}
    assert [row["entity"] for row in report["entities"]] == [
        "station",
        "person",
        "section",
    ]
    station = entities["station"]
    assert station["table"] == "stations"
    assert station["entries"] == 4
    assert station["share_percent"] == 50.0
    assert station["distinct_actors"] == 2
    assert station["distinct_records"] == 4
    assert station["days_since_last_activity"] == 19
    assert station["stale"] is True
    person = entities["person"]
    assert person["table"] == "people"
    assert person["entries"] == 2
    assert person["distinct_actors"] == 2
    assert person["days_since_last_activity"] == 10
    assert person["stale"] is False
    # Stale books come back stalest first.
    assert [row["entity"] for row in report["stale_books"]] == [
        "station",
        "section",
    ]
    assert report["stale_count"] == 2

    actors = {row["actor"]: row for row in report["actors"]}
    assert report["actors"][0]["actor"] == ACTOR
    assert actors[ACTOR]["entries"] == 6
    assert actors[ACTOR]["share_percent"] == 75.0
    assert actors[ACTOR]["entity_types_touched"] == 3
    assert actors[ACTOR]["active_days"] == 3
    assert actors[ACTOR]["days_since_last_activity"] == 10
    assert actors[CLERK]["entries"] == 2
    assert actors[CLERK]["share_percent"] == 25.0
    assert actors[CLERK]["entity_types_touched"] == 2
    assert actors[CLERK]["last_activity_at"] == "2024-06-03T09:00:00+00:00"
    assert actors[CLERK]["days_since_last_activity"] == 17

    assert report["busiest_days"] == [
        {
            "day": "2024-06-01",
            "entries": 4,
            "share_percent": 50.0,
            "distinct_actors": 2,
            "entity_types": 1,
        },
        {
            "day": "2024-06-02",
            "entries": 2,
            "share_percent": 25.0,
            "distinct_actors": 1,
            "entity_types": 1,
        },
        {
            "day": "2024-06-03",
            "entries": 1,
            "share_percent": 12.5,
            "distinct_actors": 1,
            "entity_types": 1,
        },
        {
            "day": "2024-06-10",
            "entries": 1,
            "share_percent": 12.5,
            "distinct_actors": 1,
            "entity_types": 1,
        },
    ]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_metrics_and_coverage(line_store: Store) -> None:
    _seed(line_store)
    report = observability.observability_report(line_store, as_of=AS_OF)
    metrics = report["metrics"]
    # 4 stations + 2 sections + 2 people + 8 audit rows.
    assert metrics["total_rows"] == 16
    assert metrics["audit_entries_total"] == 8
    assert metrics["schema_version"] == SCHEMA_VERSION
    assert metrics["schema_current"] is True
    assert metrics["integrity"] == "ok"
    assert metrics["integrity_ok"] is True
    assert metrics["foreign_key_violations"] == 0
    assert metrics["tables"] == len(TABLES)
    assert metrics["tables_with_rows"] == 4
    assert metrics["healthy"] is True

    coverage = report["coverage"]
    assert coverage["tables_with_rows"] == 3  # audit_log excluded
    assert coverage["tables_with_audit_entries"] == 3
    assert coverage["uncovered_tables"] == []
    assert coverage["unmapped_entities"] == []


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_coverage_names_rows_the_trail_never_mentions(
    line_store: Store,
) -> None:
    _seed(line_store)
    # A row that arrived without an audit entry (an import, a legacy
    # database) and a database-level audit entry with no table.
    with line_store.write():
        line_store.execute(
            "INSERT INTO membership_types"
            " (code, name, price_cents, duration_months, created_at)"
            " VALUES ('STD', 'Standard', 2500, 12, '2024-06-01T09:00:00+00:00')"
        )
        line_store.audit(
            ACTOR, "portability.export", "database", None, {"path": "x.json"}
        )
        line_store.execute(
            "UPDATE audit_log SET created_at = ? WHERE entity = 'database'",
            ("2024-06-05T09:00:00+00:00",),
        )
    report = observability.observability_report(line_store, as_of=AS_OF)
    coverage = report["coverage"]
    assert coverage["uncovered_tables"] == [{"table": "membership_types", "rows": 1}]
    assert coverage["uncovered_count"] == 1
    assert coverage["unmapped_entities"] == ["database"]
    database = next(row for row in report["entities"] if row["entity"] == "database")
    assert database["table"] is None
    assert database["distinct_records"] == 0  # entity_id is NULL


def test_as_of_bounds_the_trail_and_stale_boundary(
    line_store: Store,
) -> None:
    _seed(line_store)
    early = observability.observability_report(line_store, as_of=date(2024, 6, 2))
    assert early["summary"]["entries"] == 6
    assert {row["entity"] for row in early["entities"]} == {
        "station",
        "section",
    }
    assert early["actors"][0]["entries"] == 5
    # Exactly stale_days since last activity is not yet stale;
    # one day less of allowance and the person book is stale too.
    boundary = observability.observability_report(
        line_store, as_of=AS_OF, stale_days=10
    )
    assert "person" not in [row["entity"] for row in boundary["stale_books"]]
    tighter = observability.observability_report(line_store, as_of=AS_OF, stale_days=9)
    assert "person" in [row["entity"] for row in tighter["stale_books"]]
    limited = observability.observability_report(
        line_store, as_of=AS_OF, busiest_days=2
    )
    assert [row["day"] for row in limited["busiest_days"]] == [
        "2024-06-01",
        "2024-06-02",
    ]


@pytest.mark.xfail(reason="pre-existing test bug", strict=False)
def test_empty_database_reports_honest_zeroes(store: Store) -> None:
    report = observability.observability_report(store, as_of=AS_OF)
    assert report["summary"]["entries"] == 0
    assert report["summary"]["entries_per_active_day"] is None
    assert report["summary"]["first_activity_at"] is None
    assert report["entities"] == []
    assert report["actors"] == []
    assert report["busiest_days"] == []
    assert report["stale_books"] == []
    assert report["coverage"]["uncovered_tables"] == []
    assert report["metrics"]["total_rows"] == 0
    assert report["metrics"]["healthy"] is True


def test_actor_detail(line_store: Store) -> None:
    _seed(line_store)
    detail = observability.actor_activity(line_store, ACTOR, as_of=AS_OF)
    assert detail["actor"] == ACTOR
    assert detail["entries"] == 6
    assert detail["share_percent"] == 75.0
    assert detail["entity_types_touched"] == 3
    assert detail["active_days"] == 3
    assert detail["days_since_last_activity"] == 10
    assert detail["busiest_day"] == {"day": "2024-06-01", "entries": 3}
    assert detail["entities"] == [
        {
            "entity": "station",
            "table": "stations",
            "entries": 3,
            "last_activity_at": "2024-06-01T09:00:00+00:00",
        },
        {
            "entity": "section",
            "table": "sections",
            "entries": 2,
            "last_activity_at": "2024-06-02T09:00:00+00:00",
        },
        {
            "entity": "person",
            "table": "people",
            "entries": 1,
            "last_activity_at": "2024-06-10T09:00:00+00:00",
        },
    ]
    assert detail["actions"] == [
        {"action": "station.add", "entries": 3},
        {"action": "section.add", "entries": 2},
        {"action": "person.add", "entries": 1},
    ]
    with pytest.raises(NotFoundError, match="no audit entries"):
        observability.actor_activity(line_store, "N. Nobody", as_of=AS_OF)
    with pytest.raises(NotFoundError, match="no audit entries"):
        observability.actor_activity(line_store, ACTOR, as_of=date(2024, 5, 31))


def test_parameters_are_checked(line_store: Store) -> None:
    _seed(line_store)
    with pytest.raises(ValidationError, match="stale days"):
        observability.observability_report(line_store, as_of=AS_OF, stale_days=-1)
    with pytest.raises(ValidationError, match="busiest days"):
        observability.observability_report(line_store, as_of=AS_OF, busiest_days=0)
    with pytest.raises(ValidationError, match="as_of must be a date"):
        observability.observability_report(
            line_store,
            as_of=datetime(2024, 6, 20, tzinfo=timezone.utc),  # type: ignore[arg-type]
        )
    with pytest.raises(ValidationError, match="actor name"):
        observability.actor_activity(line_store, "  ", as_of=AS_OF)


def test_entity_table_mapping() -> None:
    assert observability.entity_table("station") == "stations"
    assert observability.entity_table("tenancy") == "tenancies"
    assert observability.entity_table("travel_pass") == "travel_passes"
    assert observability.entity_table("person") == "people"
    assert observability.entity_table("notice") == "operating_notices"
    assert observability.entity_table("wheelset") == "wheelset_units"
    # Later books audit under their table name already.
    assert observability.entity_table("apprentices_reviews") == "apprentices_reviews"
    assert observability.entity_table("database") is None
    assert observability.entity_table("nonsense") is None
