"""Volunteer recruitment: from first enquiry to first turn.

A heritage railway runs on volunteers it has not met yet.  This
module is the pipeline that finds them: a campaign names the role
it is filling and how many people it needs, applicants move
through screening, induction and a trial turn, and acceptance is
the moment an applicant becomes a person on the crew book -- the
same transaction creates (or links) the person row, so nobody is
"accepted" in one book and missing from the other.

The funnel is honest about where people fall out.  Every stage
change is an event row with its date, rejection and withdrawal
require a reason, and the report derives conversion by stage and
by source, the median days from application to acceptance, and the
applicants who have sat in one stage long enough to be going cold.
A campaign that has filled its target waitlists further trial
passes instead of over-recruiting by enthusiasm, and closing a
campaign with undecided applicants either refuses or, forced,
withdraws them with the reason on the record -- nobody is left in
limbo by a closed campaign.
"""

from __future__ import annotations

from datetime import date
from statistics import median
from typing import Any

from .crew import ROLES, add_person, get_person
from .errors import ConflictError, ValidationError
from .lookups import child_rows, person_code, rows_by_id
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import normalize_code, require_choice, require_int_range, require_text

# Campaigns recruit for crew roles and for the station roles the
# duty-shift book rosters; both lists live elsewhere, this is the
# union a campaign may name.
TARGET_ROLES = ROLES + (
    "station_host",
    "booking_office",
    "cafe",
    "shop",
    "museum_guide",
    "cleaner",
    "car_park",
)
SOURCES = (
    "word_of_mouth",
    "website",
    "open_day",
    "member",
    "social",
    "press",
    "other",
)
CAMPAIGN_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("closed", "cancelled"),
    "closed": (),
    "cancelled": (),
}
STAGES: dict[str, tuple[str, ...]] = {
    "applied": ("screened", "rejected", "withdrawn"),
    "screened": ("induction", "rejected", "withdrawn"),
    "induction": ("trial", "rejected", "withdrawn"),
    "trial": ("accepted", "waitlisted", "rejected", "withdrawn"),
    "waitlisted": ("accepted", "rejected", "withdrawn"),
    "accepted": (),
    "rejected": (),
    "withdrawn": (),
}
# The forward path, in order, for funnel conversion.
FUNNEL = ("applied", "screened", "induction", "trial", "accepted")
TERMINAL = ("accepted", "rejected", "withdrawn")
DEFAULT_STALE_DAYS = 21


def get_campaign(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "recruitment_campaigns", ref, "recruitment campaign")


def get_applicant(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "recruitment_applicants", ref, "applicant")


def _campaign_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    applicants = child_rows(
        store, "recruitment_applicants", "campaign_id", int(row["id"]), "applied_on, id"
    )
    by_stage = {
        stage: sum(1 for a in applicants if a["stage"] == stage) for stage in STAGES
    }
    accepted = by_stage["accepted"]
    return {
        "id": row["id"],
        "code": row["code"],
        "title": row["title"],
        "target_role": row["target_role"],
        "target_count": row["target_count"],
        "opens_on": row["opens_on"],
        "closes_on": row["closes_on"],
        "status": row["status"],
        "notes": row["notes"],
        "applicants": len(applicants),
        "by_stage": by_stage,
        "accepted": accepted,
        "places_left": max(0, int(row["target_count"]) - accepted),
        "filled": accepted >= int(row["target_count"]),
    }


def _applicant_view(
    store: Store, row: dict[str, Any], *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    campaign = get_campaign(store, int(row["campaign_id"]))
    events = child_rows(
        store, "recruitment_events", "applicant_id", int(row["id"]), "on_date, id"
    )
    stage_since = date.fromisoformat(str(row["stage_changed_on"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "campaign": campaign["code"],
        "target_role": campaign["target_role"],
        "name": row["name"],
        "contact": row["contact"],
        "source": row["source"],
        "stage": row["stage"],
        "applied_on": row["applied_on"],
        "stage_since": row["stage_changed_on"],
        "days_in_stage": (on - stage_since).days,
        "person": person_code(store, row["person_id"]),
        "decision_reason": row["decision_reason"] or None,
        "history": [
            {
                "from": event["from_stage"],
                "to": event["to_stage"],
                "on": event["on_date"],
                "note": event["note"],
            }
            for event in events
        ],
    }


def create_campaign(
    store: Store,
    actor: str | None,
    *,
    title: str,
    target_role: str,
    target_count: int,
    opens_on: date,
    closes_on: date,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    title = require_text(title, what="campaign title", max_len=160)
    require_choice(target_role, TARGET_ROLES, "target role")
    require_int_range(target_count, what="target count", low=1, high=200)
    if closes_on <= opens_on:
        raise ValidationError(
            f"campaign closes {closes_on.isoformat()} no later than it"
            f" opens {opens_on.isoformat()}"
        )
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    with store.write():
        code = next_code(store, "recruitment_campaigns", "RC")
        campaign_id = store.execute(
            "INSERT INTO recruitment_campaigns (code, title, target_role,"
            " target_count, opens_on, closes_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                title,
                target_role,
                target_count,
                opens_on.isoformat(),
                closes_on.isoformat(),
                notes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "recruitment.campaign_create",
            "recruitment_campaign",
            campaign_id,
            {"code": code, "target_role": target_role},
        )
        return _campaign_view(store, get_campaign(store, campaign_id))


def set_campaign_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Open, close or cancel a campaign.

    Closing (or cancelling) with applicants still in the funnel
    refuses unless ``force`` withdraws each of them with the reason
    recorded, so a closed campaign never leaves anyone undecided.
    """
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_campaign(store, ref)
        check_transition(
            "recruitment campaign", str(row["status"]), status, CAMPAIGN_STATUSES
        )
        if status in ("closed", "cancelled"):
            undecided = [
                a
                for a in child_rows(
                    store,
                    "recruitment_applicants",
                    "campaign_id",
                    int(row["id"]),
                    "id",
                )
                if a["stage"] not in TERMINAL
            ]
            if undecided and not force:
                raise ConflictError(
                    f"campaign {row['code']} still has {len(undecided)}"
                    " undecided applicant(s); decide them first or close"
                    " with force to withdraw them on the record"
                )
            for applicant in undecided:
                _move(
                    store,
                    actor,
                    applicant,
                    "withdrawn",
                    on=on,
                    reason=f"campaign {row['code']} {status}",
                )
        store.execute(
            "UPDATE recruitment_campaigns SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            f"recruitment.campaign_{status}",
            "recruitment_campaign",
            int(row["id"]),
            {"code": row["code"], "from": row["status"]},
        )
        return _campaign_view(store, get_campaign(store, int(row["id"])))


def list_campaigns(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in CAMPAIGN_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(CAMPAIGN_STATUSES)}")
    sql = "SELECT * FROM recruitment_campaigns"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY opens_on, id"
    return [_campaign_view(store, row) for row in store.all(sql, params)]


def show_campaign(store: Store, ref: str | int) -> dict[str, Any]:
    return _campaign_view(store, get_campaign(store, ref))


def add_applicant(
    store: Store,
    actor: str | None,
    *,
    campaign_ref: str | int,
    name: str,
    contact: str,
    source: str,
    applied_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    name = require_text(name, what="applicant name", max_len=120)
    contact = require_text(contact, what="contact", max_len=160)
    require_choice(source, SOURCES, "source")
    applied_on = applied_on or date.today()
    with store.write():
        campaign = get_campaign(store, campaign_ref)
        if campaign["status"] != "open":
            raise ConflictError(
                f"campaign {campaign['code']} is {campaign['status']};"
                " applicants join an open campaign"
            )
        if not (
            str(campaign["opens_on"])
            <= applied_on.isoformat()
            <= str(campaign["closes_on"])
        ):
            raise ConflictError(
                f"applied {applied_on.isoformat()} outside campaign"
                f" {campaign['code']} window {campaign['opens_on']}"
                f" to {campaign['closes_on']}"
            )
        duplicate = store.one(
            "SELECT code, stage FROM recruitment_applicants"
            " WHERE campaign_id = ? AND lower(contact) = lower(?)"
            " AND stage NOT IN ('rejected', 'withdrawn')",
            (campaign["id"], contact),
        )
        if duplicate is not None:
            raise ConflictError(
                f"{contact} already applied to {campaign['code']} as"
                f" {duplicate['code']} ({duplicate['stage']})"
            )
        code = next_code(store, "recruitment_applicants", "APP")
        applicant_id = store.execute(
            "INSERT INTO recruitment_applicants (code, campaign_id, name,"
            " contact, source, applied_on, stage_changed_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                campaign["id"],
                name,
                contact,
                source,
                applied_on.isoformat(),
                applied_on.isoformat(),
                now_iso(),
            ),
        )
        store.execute(
            "INSERT INTO recruitment_events (applicant_id, from_stage,"
            " to_stage, on_date, note, created_at) VALUES (?, NULL,"
            " 'applied', ?, '', ?)",
            (applicant_id, applied_on.isoformat(), now_iso()),
        )
        store.audit(
            actor,
            "recruitment.applicant_add",
            "recruitment_applicant",
            applicant_id,
            {"code": code, "campaign": campaign["code"], "source": source},
        )
        return _applicant_view(store, get_applicant(store, applicant_id), on=applied_on)


def _move(
    store: Store,
    actor: str,
    applicant: dict[str, Any],
    stage: str,
    *,
    on: date,
    reason: str = "",
    note: str = "",
    person_id: int | None = None,
) -> None:
    """One stage change: row, event and audit in the caller's txn."""
    store.execute(
        "UPDATE recruitment_applicants SET stage = ?,"
        " stage_changed_on = ?, decision_reason = ?,"
        " person_id = COALESCE(?, person_id) WHERE id = ?",
        (stage, on.isoformat(), reason, person_id, applicant["id"]),
    )
    store.execute(
        "INSERT INTO recruitment_events (applicant_id, from_stage,"
        " to_stage, on_date, note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            applicant["id"],
            applicant["stage"],
            stage,
            on.isoformat(),
            note or reason,
            now_iso(),
        ),
    )
    store.audit(
        actor,
        f"recruitment.{stage}",
        "recruitment_applicant",
        int(applicant["id"]),
        {"code": applicant["code"], "from": applicant["stage"]},
    )


def advance_applicant(
    store: Store,
    actor: str | None,
    ref: str | int,
    stage: str,
    *,
    on: date | None = None,
    reason: str = "",
    note: str = "",
    person_code_new: str | None = None,
    person_ref: str | int | None = None,
) -> dict[str, Any]:
    """Move an applicant one stage, or decide them.

    Acceptance is the join with the crew book: give either a new
    person code (the person is created as a volunteer joining that
    day) or an existing person to link.  A campaign that has
    already accepted its target refuses another acceptance -- the
    honest move is the waitlist.
    """
    actor = require_actor(actor)
    on = on or date.today()
    if stage in ("rejected", "withdrawn"):
        reason = require_text(reason, what=f"{stage} reason", max_len=300)
    with store.write():
        applicant = get_applicant(store, ref)
        check_transition("applicant", str(applicant["stage"]), stage, STAGES)
        if on.isoformat() < str(applicant["stage_changed_on"]):
            raise ValidationError(
                f"stage change dated {on.isoformat()} before the"
                f" applicant reached {applicant['stage']} on"
                f" {applicant['stage_changed_on']}; the funnel runs forwards"
            )
        person_id: int | None = None
        if stage == "accepted":
            campaign = get_campaign(store, int(applicant["campaign_id"]))
            accepted = store.one(
                "SELECT COUNT(*) AS n FROM recruitment_applicants"
                " WHERE campaign_id = ? AND stage = 'accepted'",
                (campaign["id"],),
            )
            if accepted is not None and int(accepted["n"]) >= int(
                campaign["target_count"]
            ):
                raise ConflictError(
                    f"campaign {campaign['code']} has accepted its target"
                    f" of {campaign['target_count']}; waitlist"
                    f" {applicant['code']} instead of over-recruiting"
                )
            if person_code_new and person_ref is not None:
                raise ValidationError(
                    "give a new person code or an existing person, not both"
                )
            if person_ref is not None:
                person = get_person(store, person_ref)
                if person["status"] == "left":
                    raise ConflictError(
                        f"{person['code']} has left; a returning volunteer"
                        " rejoins under a fresh acceptance, not a link"
                    )
                person_id = int(person["id"])
            elif person_code_new:
                created = add_person(
                    store,
                    actor,
                    code=normalize_code(person_code_new, what="person code"),
                    name=str(applicant["name"]),
                    kind="volunteer",
                    joined_on=on,
                )
                person_id = int(created["id"])
            else:
                raise ValidationError(
                    "acceptance joins the crew book: give a new person"
                    " code or link an existing person"
                )
        _move(
            store,
            actor,
            applicant,
            stage,
            on=on,
            reason=reason.strip(),
            note=note.strip(),
            person_id=person_id,
        )
        return _applicant_view(store, get_applicant(store, int(applicant["id"])), on=on)


def list_applicants(
    store: Store,
    *,
    campaign_ref: str | int | None = None,
    stage: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if stage is not None and stage not in STAGES:
        raise ValidationError(f"stage must be one of {', '.join(STAGES)}")
    sql = "SELECT * FROM recruitment_applicants WHERE 1 = 1"
    params: list[Any] = []
    if campaign_ref is not None:
        sql += " AND campaign_id = ?"
        params.append(get_campaign(store, campaign_ref)["id"])
    if stage is not None:
        sql += " AND stage = ?"
        params.append(stage)
    sql += " ORDER BY applied_on, id"
    return [_applicant_view(store, row, on=on) for row in store.all(sql, tuple(params))]


def show_applicant(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _applicant_view(store, get_applicant(store, ref), on=on)


def recruitment_report(
    store: Store,
    *,
    campaign_ref: str | int | None = None,
    on: date | None = None,
    stale_days: int = DEFAULT_STALE_DAYS,
) -> dict[str, Any]:
    """Funnel conversion, source yield, pace and cold applicants."""
    on = on or date.today()
    require_int_range(stale_days, what="stale days", low=1, high=365)
    campaign = get_campaign(store, campaign_ref) if campaign_ref else None
    sql = "SELECT * FROM recruitment_applicants"
    params: tuple[Any, ...] = ()
    if campaign is not None:
        sql += " WHERE campaign_id = ?"
        params = (int(campaign["id"]),)
    applicants = store.all(sql + " ORDER BY applied_on, id", params)
    ids = [int(a["id"]) for a in applicants]
    reached: dict[int, set[str]] = {applicant_id: set() for applicant_id in ids}
    accepted_on: dict[int, date] = {}
    if ids:
        marks = ", ".join("?" for _ in ids)
        for event in store.all(
            "SELECT applicant_id, to_stage, on_date FROM recruitment_events"  # noqa: S608
            f" WHERE applicant_id IN ({marks}) ORDER BY on_date, id",
            tuple(ids),
        ):
            reached[int(event["applicant_id"])].add(str(event["to_stage"]))
            if event["to_stage"] == "accepted":
                accepted_on[int(event["applicant_id"])] = date.fromisoformat(
                    str(event["on_date"])
                )
    funnel = []
    previous: int | None = None
    for stage in FUNNEL:
        count = sum(1 for stages in reached.values() if stage in stages)
        funnel.append(
            {
                "stage": stage,
                "reached": count,
                "conversion_from_previous": (
                    round(100.0 * count / previous, 1) if previous else None
                ),
            }
        )
        previous = count
    by_source = []
    for source in SOURCES:
        from_source = [a for a in applicants if a["source"] == source]
        if not from_source:
            continue
        accepted = sum(1 for a in from_source if a["stage"] == "accepted")
        by_source.append(
            {
                "source": source,
                "applicants": len(from_source),
                "accepted": accepted,
                "acceptance_rate": round(100.0 * accepted / len(from_source), 1),
            }
        )
    days_to_accept = [
        (accepted_on[int(a["id"])] - date.fromisoformat(str(a["applied_on"]))).days
        for a in applicants
        if int(a["id"]) in accepted_on
    ]
    campaigns = rows_by_id(
        store,
        "recruitment_campaigns",
        [int(a["campaign_id"]) for a in applicants],
    )
    stale = [
        {
            "code": a["code"],
            "name": a["name"],
            "campaign": campaigns[int(a["campaign_id"])]["code"],
            "stage": a["stage"],
            "days_in_stage": (on - date.fromisoformat(str(a["stage_changed_on"]))).days,
        }
        for a in applicants
        if a["stage"] not in TERMINAL
        and (on - date.fromisoformat(str(a["stage_changed_on"]))).days > stale_days
    ]
    return {
        "on": on.isoformat(),
        "campaign": campaign["code"] if campaign else None,
        "applicants": len(applicants),
        "funnel": funnel,
        "by_source": by_source,
        "accepted": sum(1 for a in applicants if a["stage"] == "accepted"),
        "rejected": sum(1 for a in applicants if a["stage"] == "rejected"),
        "withdrawn": sum(1 for a in applicants if a["stage"] == "withdrawn"),
        "waitlisted": sum(1 for a in applicants if a["stage"] == "waitlisted"),
        "median_days_to_accept": (
            float(median(days_to_accept)) if days_to_accept else None
        ),
        "stale_days": stale_days,
        "stale": sorted(stale, key=lambda s: -int(s["days_in_stage"])),
    }
