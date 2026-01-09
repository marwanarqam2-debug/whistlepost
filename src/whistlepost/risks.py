"""The risk register: hazards scored before they become incidents.

The incident book records what happened; this register records what
could.  A hazard names its category (the incident book's kinds, so
the two can be read against each other), where it lives, an owner,
and an inherent score on the usual five-by-five matrix --
likelihood times severity, banded low, medium, high or extreme.
Controls are recorded against the hazard by kind, and a review
re-scores the residual risk with the controls in place; the
residual score, never the inherent one, is what the report ranks.

The lifecycle keeps the register honest.  A hazard cannot close
while its residual band is high or extreme -- it must be mitigated
further or formally accepted with a reason by name.  Reviews carry
a due date, and overdue reviews of high residual risks head the
report's attention list.  Incident counts per category over the
last year ride alongside, so a category with incidents but no
hazard, or a hazard scored low while incidents pile up, is visible
rather than a matter of opinion.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, ValidationError
from .line import get_section, get_station
from .lookups import child_rows, person_code, rows_by_id
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

CATEGORIES = (
    "derailment",
    "collision",
    "spad",
    "near_miss",
    "level_crossing",
    "trespass",
    "passenger_injury",
    "staff_injury",
    "fire",
    "infrastructure_failure",
    "other",
)
CONTROL_KINDS = ("elimination", "engineering", "administrative", "ppe")
STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("mitigating", "accepted", "closed"),
    "mitigating": ("open", "accepted", "closed"),
    "accepted": ("open", "mitigating", "closed"),
    "closed": (),
}
DECISIONS = ("continue", "escalate", "accept", "close")
DEFAULT_REVIEW_MONTHS = 12


def band(score: int) -> str:
    if score >= 15:
        return "extreme"
    if score >= 10:
        return "high"
    if score >= 5:
        return "medium"
    return "low"


def get_hazard(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "risk_hazards", ref, "hazard")


def _latest_review(store: Store, hazard_id: int) -> dict[str, Any] | None:
    rows = child_rows(store, "risk_reviews", "hazard_id", hazard_id, "on_date, id")
    return rows[-1] if rows else None


def _view(store: Store, row: dict[str, Any], *, on: date) -> dict[str, Any]:
    controls = child_rows(store, "risk_controls", "hazard_id", int(row["id"]), "id")
    reviews = child_rows(
        store, "risk_reviews", "hazard_id", int(row["id"]), "on_date, id"
    )
    latest = reviews[-1] if reviews else None
    inherent = int(row["likelihood"]) * int(row["severity"])
    if latest is not None:
        residual_likelihood = int(latest["residual_likelihood"])
        residual_severity = int(latest["residual_severity"])
    else:
        residual_likelihood = int(row["likelihood"])
        residual_severity = int(row["severity"])
    residual = residual_likelihood * residual_severity
    stations = rows_by_id(
        store,
        "stations",
        [int(row["station_id"])] if row["station_id"] is not None else [],
    )
    sections = rows_by_id(
        store,
        "sections",
        [int(row["section_id"])] if row["section_id"] is not None else [],
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "category": row["category"],
        "station": (
            stations[int(row["station_id"])]["code"]
            if row["station_id"] is not None
            else None
        ),
        "section": (
            sections[int(row["section_id"])]["code"]
            if row["section_id"] is not None
            else None
        ),
        "owner": person_code(store, row["owner_id"]),
        "status": row["status"],
        "likelihood": row["likelihood"],
        "severity": row["severity"],
        "inherent_score": inherent,
        "inherent_band": band(inherent),
        "residual_likelihood": residual_likelihood,
        "residual_severity": residual_severity,
        "residual_score": residual,
        "residual_band": band(residual),
        "reviewed": latest is not None,
        "last_review_on": latest["on_date"] if latest else None,
        "review_due_on": row["review_due_on"],
        "review_overdue": bool(
            row["status"] != "closed" and str(row["review_due_on"]) < on.isoformat()
        ),
        "accepted_reason": row["accepted_reason"] or None,
        "controls": [
            {
                "kind": control["kind"],
                "description": control["description"],
                "added_on": control["added_on"],
            }
            for control in controls
        ],
        "reviews": [
            {
                "on": review["on_date"],
                "reviewer": person_code(store, review["reviewer_id"]),
                "residual_score": int(review["residual_likelihood"])
                * int(review["residual_severity"]),
                "decision": review["decision"],
                "notes": review["notes"],
            }
            for review in reviews
        ],
    }


def create_hazard(
    store: Store,
    actor: str | None,
    *,
    title: str,
    category: str,
    likelihood: int,
    severity: int,
    owner_ref: str | int,
    review_due_on: date,
    station_ref: str | int | None = None,
    section_ref: str | int | None = None,
    description: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="hazard title", max_len=200)
    require_choice(category, CATEGORIES, "category")
    require_int_range(likelihood, what="likelihood", low=1, high=5)
    require_int_range(severity, what="severity", low=1, high=5)
    description = (
        require_text(description, what="description", max_len=500)
        if description.strip()
        else ""
    )
    if station_ref is not None and section_ref is not None:
        raise ValidationError("a hazard lives at a station or a section, not both")
    with store.write():
        owner = get_person(store, owner_ref)
        if owner["status"] == "left":
            raise ConflictError(
                f"owner {owner['code']} has left; hazards need a live owner"
            )
        station_id = (
            int(get_station(store, station_ref)["id"])
            if station_ref is not None
            else None
        )
        section_id = (
            int(get_section(store, section_ref)["id"])
            if section_ref is not None
            else None
        )
        code = next_code(store, "risk_hazards", "RSK")
        hazard_id = store.execute(
            "INSERT INTO risk_hazards (code, title, category, station_id,"
            " section_id, owner_id, likelihood, severity, review_due_on,"
            " description, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                title,
                category,
                station_id,
                section_id,
                owner["id"],
                likelihood,
                severity,
                review_due_on.isoformat(),
                description,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "risks.hazard_create",
            "risk_hazard",
            hazard_id,
            {"code": code, "category": category},
        )
        return _view(store, get_hazard(store, hazard_id), on=date.today())


def add_control(
    store: Store,
    actor: str | None,
    hazard_ref: str | int,
    *,
    kind: str,
    description: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(kind, CONTROL_KINDS, "control kind")
    description = require_text(description, what="control", max_len=300)
    with store.write():
        hazard = get_hazard(store, hazard_ref)
        if hazard["status"] == "closed":
            raise ConflictError(
                f"hazard {hazard['code']} is closed; controls belong"
                " to a live hazard"
            )
        control_id = store.execute(
            "INSERT INTO risk_controls (hazard_id, kind, description,"
            " added_on, created_at) VALUES (?, ?, ?, ?, ?)",
            (hazard["id"], kind, description, on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "risks.control_add",
            "risk_hazard",
            int(hazard["id"]),
            {"code": hazard["code"], "kind": kind, "control_id": control_id},
        )
        return _view(store, get_hazard(store, int(hazard["id"])), on=on)


def review_hazard(
    store: Store,
    actor: str | None,
    hazard_ref: str | int,
    *,
    reviewer_ref: str | int,
    residual_likelihood: int,
    residual_severity: int,
    decision: str,
    on: date | None = None,
    next_review_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Re-score residual risk; the review moves the due date on."""
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(decision, DECISIONS, "decision")
    require_int_range(residual_likelihood, what="residual likelihood", low=1, high=5)
    require_int_range(residual_severity, what="residual severity", low=1, high=5)
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    if next_review_on is not None and next_review_on <= on:
        raise ValidationError("the next review must be after this one")
    with store.write():
        hazard = get_hazard(store, hazard_ref)
        if hazard["status"] == "closed":
            raise ConflictError(f"hazard {hazard['code']} is closed")
        reviewer = get_person(store, reviewer_ref)
        residual = residual_likelihood * residual_severity
        if decision == "close" and band(residual) in ("high", "extreme"):
            raise ConflictError(
                f"residual risk is {band(residual)} ({residual});"
                " a hazard that hot cannot close -- mitigate or accept it"
            )
        if decision == "accept" and not notes:
            raise ValidationError("accepting a risk needs the reason on the record")
        review_id = store.execute(
            "INSERT INTO risk_reviews (hazard_id, reviewer_id, on_date,"
            " residual_likelihood, residual_severity, decision, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                hazard["id"],
                reviewer["id"],
                on.isoformat(),
                residual_likelihood,
                residual_severity,
                decision,
                notes,
                now_iso(),
            ),
        )
        status = {"close": "closed", "accept": "accepted"}.get(
            decision, str(hazard["status"])
        )
        due = next_review_on or (on + timedelta(days=365))
        store.execute(
            "UPDATE risk_hazards SET status = ?, review_due_on = ?,"
            " accepted_reason = ? WHERE id = ?",
            (
                status,
                due.isoformat(),
                notes if decision == "accept" else hazard["accepted_reason"],
                hazard["id"],
            ),
        )
        store.audit(
            actor,
            "risks.review",
            "risk_hazard",
            int(hazard["id"]),
            {"code": hazard["code"], "decision": decision, "review_id": review_id},
        )
        return _view(store, get_hazard(store, int(hazard["id"])), on=on)


def set_hazard_status(
    store: Store,
    actor: str | None,
    hazard_ref: str | int,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        hazard = get_hazard(store, hazard_ref)
        check_transition("hazard", str(hazard["status"]), status, STATUSES)
        view = _view(store, hazard, on=on)
        if status == "closed" and view["residual_band"] in ("high", "extreme"):
            raise ConflictError(
                f"hazard {hazard['code']} residual risk is"
                f" {view['residual_band']} ({view['residual_score']});"
                " mitigate it or accept it by name before closing"
            )
        if status == "accepted":
            reason = require_text(reason, what="acceptance reason", max_len=300)
        store.execute(
            "UPDATE risk_hazards SET status = ?, accepted_reason = ?" " WHERE id = ?",
            (
                status,
                reason if status == "accepted" else hazard["accepted_reason"],
                hazard["id"],
            ),
        )
        store.audit(
            actor,
            f"risks.{status}",
            "risk_hazard",
            int(hazard["id"]),
            {"code": hazard["code"], "from": hazard["status"]},
        )
        return _view(store, get_hazard(store, int(hazard["id"])), on=on)


def list_hazards(
    store: Store,
    *,
    status: str | None = None,
    category: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    if category is not None:
        require_choice(category, CATEGORIES, "category")
    sql = "SELECT * FROM risk_hazards WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if category is not None:
        sql += " AND category = ?"
        params.append(category)
    rows = store.all(sql, tuple(params))
    views = [_view(store, row, on=on) for row in rows]
    views.sort(key=lambda v: (-int(v["residual_score"]), str(v["code"])))
    return views


def show_hazard(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_hazard(store, ref), on=on or date.today())


def risk_report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Residual bands, overdue reviews and incidents by category."""
    on = on or date.today()
    views = list_hazards(store, on=on)
    live = [v for v in views if v["status"] != "closed"]
    bands: dict[str, int] = {}
    for view in live:
        bands[str(view["residual_band"])] = bands.get(str(view["residual_band"]), 0) + 1
    overdue = [v for v in live if v["review_overdue"]]
    since = (on - timedelta(days=365)).isoformat()
    incident_rows = store.all(
        "SELECT kind, COUNT(*) AS n FROM incidents"
        " WHERE occurred_on BETWEEN ? AND ? GROUP BY kind",
        (since, on.isoformat()),
    )
    incidents = {str(row["kind"]): int(row["n"]) for row in incident_rows}
    categories = []
    for category in CATEGORIES:
        hazards = [v for v in live if v["category"] == category]
        if not hazards and category not in incidents:
            continue
        categories.append(
            {
                "category": category,
                "live_hazards": len(hazards),
                "worst_residual": max(
                    (int(v["residual_score"]) for v in hazards), default=None
                ),
                "incidents_last_year": incidents.get(category, 0),
                "uncovered": bool(incidents.get(category, 0) and not hazards),
            }
        )
    return {
        "on": on.isoformat(),
        "hazards": len(views),
        "live": len(live),
        "bands": bands,
        "top_risks": live[:10],
        "overdue_reviews": overdue,
        "categories": categories,
    }
