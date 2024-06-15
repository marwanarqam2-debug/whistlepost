"""Lineside ecology: habitat sites, protected species and licences.

Vegetation clearance (``vegetation.py``) keeps growth off the rail;
this module is the wildlife book that says what lives lineside and
when the railway may disturb it.  A habitat site is a named patch
along the line -- woodland, wetland, grassland, hedgerow, pond or
embankment -- tied to its nearest station, its section, or both
(the station must then be an endpoint of the section).  Species
records are dated evidence at a site: what was seen, how many, by
whom, and whether the evidence shows breeding.

Protection is derived, never asserted per record.  Each protected
class carries seasonal restriction windows -- nesting birds and
Schedule 1 species through the breeding season, bats through
hibernation and the maternity season, great crested newts in the
pond season, badgers while cubs are dependent.  A works-clearance
check for proposed dates refuses disturbing work at a site where a
protected class was recorded recently (three years, five where the
record shows breeding) and the dates overlap that class's window,
unless an ecological licence covers the class, the site (or the
whole line) and the whole works period.  A licence whose linked
mitigation was due before the works start does not clear anything
until that mitigation is actually done, and an expired, revoked or
part-period licence clears nothing at all.  Disturbing work is also
refused where an invasive stand (knotweed, balsam, rhododendron,
hogweed) is still active, because soil movement spreads it; a
walk-over inspection disturbs nothing and always clears.

Condition surveys score a site 0-100; the latest survey sets the
site's condition and its next management-plan review two years out,
and overdue reviews surface in the due list.  Mitigation actions
(nest and bat boxes, pond creation, hedge planting, fencing,
signage) are planned against a site and optionally a licence, whose
class they must suit.  Invasive stands are treated in rounds and
checked afterwards; eradication may only be declared after three
consecutive clear checks spanning at least a year, with no positive
check in the last twelve months and a recent final check -- and a
positive check on an eradicated stand puts it straight back to
active, because regrowth does not care what the book said.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_money, require_choice, require_int_range, require_text

Ref = str | int
HABITAT_TYPES = ("woodland", "wetland", "grassland", "hedgerow", "pond", "embankment")
PROTECTED_CLASSES = (
    "schedule1",
    "bats",
    "great_crested_newt",
    "badger",
    "nesting_birds",
)
RECORD_CLASSES = PROTECTED_CLASSES + ("none",)
EVIDENCE_KINDS = (
    "sighting",
    "call",
    "droppings",
    "tracks",
    "nest",
    "roost",
    "egg",
    "photo",
)
# Evidence that can show breeding; droppings, tracks, calls and
# photographs show presence, not a breeding attempt.
BREEDING_EVIDENCE = ("sighting", "nest", "roost", "egg")
SITE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
MITIGATION_KINDS = (
    "nest_box",
    "bat_box",
    "pond_creation",
    "hedge_planting",
    "fencing",
    "signage",
)
MITIGATION_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
# Which licence classes a mitigation kind can discharge.  Hedge
# planting and signage are general compensation and suit any class.
MITIGATION_LICENCE_CLASSES: dict[str, tuple[str, ...]] = {
    "nest_box": ("nesting_birds", "schedule1"),
    "bat_box": ("bats",),
    "pond_creation": ("great_crested_newt",),
    "hedge_planting": PROTECTED_CLASSES,
    "fencing": ("badger", "great_crested_newt"),
    "signage": PROTECTED_CLASSES,
}
INVASIVE_SPECIES = (
    "japanese_knotweed",
    "himalayan_balsam",
    "rhododendron",
    "giant_hogweed",
)
TREATMENT_METHODS = (
    "herbicide",
    "cutting",
    "digging",
    "burning",
    "grazing",
    "covering",
)
STAND_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("eradicated",),
    "eradicated": ("active",),
}
WORKS_KINDS = ("groundworks", "clearance", "construction", "planting", "inspection")
# Work that disturbs wildlife or moves soil; inspection is a
# walk-over and disturbs neither.
DISTURBING_WORKS = ("groundworks", "clearance", "construction", "planting")
# Seasonal restriction windows per protected class, as
# (label, (start month, day), (end month, day)); a window whose end
# precedes its start wraps over the new year.
Window = tuple[str, tuple[int, int], tuple[int, int]]
RESTRICTION_WINDOWS: dict[str, tuple[Window, ...]] = {
    "schedule1": (("schedule1_breeding", (3, 1), (8, 31)),),
    "nesting_birds": (("nesting_season", (3, 1), (8, 31)),),
    "bats": (
        ("bat_hibernation", (11, 1), (3, 31)),
        ("bat_maternity", (5, 1), (8, 31)),
    ),
    "great_crested_newt": (("newt_breeding", (2, 15), (6, 15)),),
    "badger": (("badger_breeding", (12, 1), (6, 30)),),
    "none": (),
}
# How long a record keeps a site restricted: ordinary presence for
# three years, breeding evidence for five.
RECORD_LOOKBACK_YEARS = 3
BREEDING_LOOKBACK_YEARS = 5
REVIEW_INTERVAL_YEARS = 2
LICENCE_EXPIRY_WARNING_DAYS = 90
ERADICATION_CLEAR_CHECKS = 3
ERADICATION_SPAN_DAYS = 365
ERADICATION_POSITIVE_FREE_DAYS = 365
ERADICATION_FINAL_CHECK_DAYS = 365
TREATMENT_INTERVAL_DAYS = 365
MAX_WORKS_DAYS = 730


def _add_years(on: date, years: int) -> date:
    """The same calendar date ``years`` later (29 Feb lands on 28 Feb)."""
    try:
        return on.replace(year=on.year + years)
    except ValueError:  # 29 February in a non-leap target year
        return on.replace(year=on.year + years, day=28)


def review_due_on(surveyed_on: date) -> date:
    """Next management-plan review after a condition survey."""
    return _add_years(surveyed_on, REVIEW_INTERVAL_YEARS)


def condition_band(score: int | None) -> str:
    """Plain-words band for a 0-100 condition score."""
    if score is None:
        return "unassessed"
    if score < 40:
        return "poor"
    if score < 70:
        return "moderate"
    return "good"


def _window_dates(
    start: tuple[int, int], end: tuple[int, int], year: int
) -> tuple[date, date]:
    """Concrete dates for the window that starts in ``year``."""
    starts = date(year, start[0], start[1])
    ends_year = year + 1 if end < start else year
    return starts, date(ends_year, end[0], end[1])


def restriction_for(protected_class: str, on: date) -> dict[str, Any] | None:
    """The seasonal restriction covering ``on``, or ``None``.

    Pure function of class and date: nesting birds are restricted
    1 March to 31 August, bats 1 November to 31 March (hibernation,
    wrapping the new year) and 1 May to 31 August (maternity),
    great crested newts 15 February to 15 June, badgers 1 December
    to 30 June, Schedule 1 species 1 March to 31 August.  The
    ``none`` class is never restricted.
    """
    require_choice(protected_class, RECORD_CLASSES, "protected class")
    for label, start, end in RESTRICTION_WINDOWS[protected_class]:
        for year in (on.year - 1, on.year):
            starts, ends = _window_dates(start, end, year)
            if starts <= on <= ends:
                return {
                    "protected_class": protected_class,
                    "restriction": label,
                    "starts_on": starts.isoformat(),
                    "ends_on": ends.isoformat(),
                }
    return None


def restrictions_between(
    protected_class: str, starts_on: date, ends_on: date
) -> list[dict[str, Any]]:
    """Every restriction window overlapping the inclusive date range."""
    require_choice(protected_class, RECORD_CLASSES, "protected class")
    if ends_on < starts_on:
        raise ValidationError("the end date is before the start date")
    found: list[dict[str, Any]] = []
    for label, start, end in RESTRICTION_WINDOWS[protected_class]:
        for year in range(starts_on.year - 1, ends_on.year + 1):
            starts, ends = _window_dates(start, end, year)
            if starts <= ends_on and starts_on <= ends:
                found.append(
                    {
                        "protected_class": protected_class,
                        "restriction": label,
                        "starts_on": starts.isoformat(),
                        "ends_on": ends.isoformat(),
                    }
                )
    return sorted(found, key=lambda w: str(w["starts_on"]))


def _get(store: Store, table: str, label: str, ref: Ref) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {label}: {ref!r}")
    return row


def get_site(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "ecology_sites", "ecology site", ref)


def get_record(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "ecology_records", "species record", ref)


def get_licence(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "ecology_licences", "ecological licence", ref)


def get_mitigation(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "ecology_mitigations", "mitigation action", ref)


def get_stand(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "ecology_invasive_stands", "invasive stand", ref)


def _active_site(store: Store, ref: Ref, what: str) -> dict[str, Any]:
    row = get_site(store, ref)
    if row["status"] != "active":
        raise ConflictError(f"{row['code']} is retired; {what} is closed")
    return row


def _person_code(store: Store, person_id: Any) -> str | None:
    if person_id is None:
        return None
    return str(get_person(store, int(person_id))["code"])


def _qualifying_records(
    store: Store, site_id: int, starts_on: date, ends_on: date
) -> list[dict[str, Any]]:
    """Protected records recent enough to restrict works on these dates.

    A record counts when it was observed no later than the works end
    and within its lookback of the works start -- three years, or
    five where the record shows breeding.
    """
    rows = store.all(
        "SELECT * FROM ecology_records WHERE site_id = ?"
        " AND protected_class <> 'none' AND observed_on <= ?"
        " ORDER BY observed_on, id",
        (site_id, ends_on.isoformat()),
    )
    qualifying = []
    for row in rows:
        years = (
            BREEDING_LOOKBACK_YEARS
            if row["breeding_evidence"]
            else RECORD_LOOKBACK_YEARS
        )
        if str(row["observed_on"]) >= _add_years(starts_on, -years).isoformat():
            qualifying.append(row)
    return qualifying


def _site_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    station = (
        get_station(store, int(row["station_id"]))["code"]
        if row["station_id"] is not None
        else None
    )
    section = (
        get_section(store, int(row["section_id"]))["code"]
        if row["section_id"] is not None
        else None
    )
    records = store.one(
        "SELECT COUNT(*) AS n FROM ecology_records WHERE site_id = ?",
        (row["id"],),
    )
    classes = sorted(
        {
            str(r["protected_class"])
            for r in _qualifying_records(store, int(row["id"]), on, on)
        }
    )
    stands = store.one(
        "SELECT COUNT(*) AS n FROM ecology_invasive_stands"
        " WHERE site_id = ? AND status = 'active'",
        (row["id"],),
    )
    planned = store.one(
        "SELECT COUNT(*) AS n FROM ecology_mitigations"
        " WHERE site_id = ? AND status = 'planned'",
        (row["id"],),
    )
    review = row["management_review_on"]
    score = int(row["condition_score"]) if row["condition_score"] is not None else None
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "habitat_type": row["habitat_type"],
        "station": station,
        "section": section,
        "area_sqm": row["area_sqm"],
        "condition_score": score,
        "condition_band": condition_band(score),
        "management_review_on": review,
        "review_overdue": review is None or str(review) < on.isoformat(),
        "status": row["status"],
        "notes": row["notes"],
        "species_records": int(records["n"]) if records else 0,
        "protected_classes": classes,
        "active_invasive_stands": int(stands["n"]) if stands else 0,
        "planned_mitigations": int(planned["n"]) if planned else 0,
    }


def _record_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "site": get_site(store, int(row["site_id"]))["code"],
        "species_name": row["species_name"],
        "protected_class": row["protected_class"],
        "individual_count": row["individual_count"],
        "observed_on": row["observed_on"],
        "observer": _person_code(store, row["observer_id"]),
        "evidence_kind": row["evidence_kind"],
        "breeding_evidence": bool(row["breeding_evidence"]),
        "notes": row["notes"],
    }


def _licence_status_on(row: dict[str, Any], on: date) -> str:
    if row["status"] == "revoked":
        return "revoked"
    if on.isoformat() < str(row["valid_from"]):
        return "not_yet_valid"
    if on.isoformat() > str(row["valid_to"]):
        return "expired"
    return "active"


def _licence_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    mitigations = store.all(
        "SELECT status, COUNT(*) AS n FROM ecology_mitigations"
        " WHERE licence_id = ? GROUP BY status",
        (row["id"],),
    )
    counts = {str(m["status"]): int(m["n"]) for m in mitigations}
    return {
        "id": row["id"],
        "code": row["code"],
        "authority": row["authority"],
        "reference": row["reference"],
        "protected_class": row["protected_class"],
        "site": (
            get_site(store, int(row["site_id"]))["code"]
            if row["site_id"] is not None
            else None
        ),
        "scope": "site" if row["site_id"] is not None else "line_wide",
        "valid_from": row["valid_from"],
        "valid_to": row["valid_to"],
        "conditions": row["conditions"],
        "fee_cents": row["fee_cents"],
        "fee": format_money(int(row["fee_cents"])),
        "status": _licence_status_on(row, on),
        "revoked_on": row["revoked_on"],
        "revoke_reason": row["revoke_reason"],
        "mitigations_planned": counts.get("planned", 0),
        "mitigations_completed": counts.get("completed", 0),
    }


def _mitigation_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    actual = row["actual_cost_cents"]
    return {
        "id": row["id"],
        "code": row["code"],
        "site": get_site(store, int(row["site_id"]))["code"],
        "licence": (
            get_licence(store, int(row["licence_id"]))["code"]
            if row["licence_id"] is not None
            else None
        ),
        "kind": row["kind"],
        "title": row["title"],
        "planned_on": row["planned_on"],
        "completed_on": row["completed_on"],
        "status": row["status"],
        "overdue": row["status"] == "planned"
        and str(row["planned_on"]) < on.isoformat(),
        "estimated_cost_cents": row["estimated_cost_cents"],
        "estimated_cost": format_money(int(row["estimated_cost_cents"])),
        "actual_cost_cents": actual,
        "actual_cost": format_money(int(actual)) if actual is not None else None,
        "cancel_reason": row["cancel_reason"],
        "notes": row["notes"],
    }


def _survey_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    surveyed = date.fromisoformat(str(row["surveyed_on"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "site": get_site(store, int(row["site_id"]))["code"],
        "surveyed_on": row["surveyed_on"],
        "condition_score": row["condition_score"],
        "condition_band": condition_band(int(row["condition_score"])),
        "surveyor": _person_code(store, row["surveyor_id"]),
        "method": row["method"],
        "notes": row["notes"],
        "review_due_on": review_due_on(surveyed).isoformat(),
    }


def _stand_checks(store: Store, stand_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM ecology_invasive_checks WHERE stand_id = ?"
        " ORDER BY checked_on, id",
        (stand_id,),
    )


def _eradication_reasons(store: Store, row: dict[str, Any], on: date) -> list[str]:
    """Why this stand cannot yet be declared eradicated; empty is ready."""
    checks = _stand_checks(store, int(row["id"]))
    reasons: list[str] = []
    streak: list[dict[str, Any]] = []
    for check in reversed(checks):
        if check["present"]:
            break
        streak.append(check)
    if len(streak) < ERADICATION_CLEAR_CHECKS:
        reasons.append(
            f"{len(streak)} consecutive clear checks;"
            f" {ERADICATION_CLEAR_CHECKS} are needed"
        )
    elif streak:
        first = date.fromisoformat(str(streak[-1]["checked_on"]))
        last = date.fromisoformat(str(streak[0]["checked_on"]))
        if (last - first).days < ERADICATION_SPAN_DAYS:
            reasons.append(
                f"clear checks span {(last - first).days} days;"
                f" they must span {ERADICATION_SPAN_DAYS}"
            )
    positives = [c for c in checks if c["present"]]
    if positives:
        last_positive = date.fromisoformat(str(positives[-1]["checked_on"]))
        if (on - last_positive).days < ERADICATION_POSITIVE_FREE_DAYS:
            reasons.append(
                f"a positive check on {last_positive.isoformat()} is inside"
                f" the last {ERADICATION_POSITIVE_FREE_DAYS} days"
            )
    if not checks:
        reasons.append("the stand has never been checked")
    else:
        last_check = date.fromisoformat(str(checks[-1]["checked_on"]))
        if (on - last_check).days > ERADICATION_FINAL_CHECK_DAYS:
            reasons.append(
                f"the last check was {last_check.isoformat()}; a final check"
                f" within {ERADICATION_FINAL_CHECK_DAYS} days is needed"
            )
    return reasons


def _stand_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    checks = _stand_checks(store, int(row["id"]))
    treatments = store.all(
        "SELECT * FROM ecology_invasive_treatments WHERE stand_id = ?"
        " ORDER BY treated_on, id",
        (row["id"],),
    )
    streak = 0
    for check in reversed(checks):
        if check["present"]:
            break
        streak += 1
    positives = [c for c in checks if c["present"]]
    if checks and checks[-1]["present"]:
        current_area = int(checks[-1]["area_sqm"])
    elif checks:
        current_area = 0
    else:
        current_area = int(row["area_sqm"])
    reasons = _eradication_reasons(store, row, on) if row["status"] == "active" else []
    if row["status"] == "eradicated":
        derived = "eradicated"
    elif not reasons:
        derived = "ready_to_declare"
    elif treatments:
        derived = "under_treatment"
    else:
        derived = "untreated"
    last_treated = treatments[-1]["treated_on"] if treatments else None
    treatment_base = last_treated or row["discovered_on"]
    return {
        "id": row["id"],
        "code": row["code"],
        "site": get_site(store, int(row["site_id"]))["code"],
        "invasive_species": row["invasive_species"],
        "area_sqm": row["area_sqm"],
        "current_area_sqm": current_area,
        "discovered_on": row["discovered_on"],
        "status": row["status"],
        "derived_status": derived,
        "treatments": len(treatments),
        "treatment_cost_cents": sum(int(t["cost_cents"]) for t in treatments),
        "last_treated_on": last_treated,
        "treatment_due": row["status"] == "active"
        and (on - date.fromisoformat(str(treatment_base))).days
        >= TREATMENT_INTERVAL_DAYS,
        "checks": len(checks),
        "consecutive_clear_checks": streak,
        "last_checked_on": checks[-1]["checked_on"] if checks else None,
        "last_positive_on": positives[-1]["checked_on"] if positives else None,
        "eligible_for_eradication": row["status"] == "active" and not reasons,
        "eradication_reasons": reasons,
        "notes": row["notes"],
    }


def add_site(
    store: Store,
    actor: str | None,
    *,
    name: str,
    habitat_type: str,
    area_sqm: int,
    station_ref: Ref | None = None,
    section_ref: Ref | None = None,
    condition_score: int | None = None,
    management_review_on: date | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    name = require_text(name, what="site name", max_len=120)
    require_choice(habitat_type, HABITAT_TYPES, "habitat type")
    area_sqm = require_int_range(area_sqm, what="area_sqm", low=1, high=1_000_000)
    if condition_score is not None:
        condition_score = require_int_range(
            condition_score, what="condition_score", low=0, high=100
        )
    if station_ref is None and section_ref is None:
        raise ValidationError(
            "a habitat site names its nearest station, its section, or both"
        )
    on = on or date.today()
    if condition_score is not None and management_review_on is None:
        management_review_on = review_due_on(on)
    with store.write():
        station_id = (
            int(get_station(store, station_ref)["id"])
            if station_ref is not None
            else None
        )
        section_id = None
        if section_ref is not None:
            section = get_section(store, section_ref)
            section_id = int(section["id"])
            if station_id is not None and station_id not in (
                int(section["from_station_id"]),
                int(section["to_station_id"]),
            ):
                raise ValidationError(
                    f"station is not an endpoint of section {section['code']};"
                    " name the section the site actually lies on"
                )
        code = next_code(store, "ecology_sites", "ECO")
        site_id = store.execute(
            "INSERT INTO ecology_sites (code, name, habitat_type,"
            " station_id, section_id, area_sqm, condition_score,"
            " management_review_on, status, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                habitat_type,
                station_id,
                section_id,
                area_sqm,
                condition_score,
                management_review_on.isoformat() if management_review_on else None,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ecology.site.add",
            "ecology_sites",
            site_id,
            {"code": code, "habitat_type": habitat_type},
        )
        return _site_view(store, get_site(store, site_id), on)


def set_site_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_site(store, ref)
        check_transition("ecology site", str(row["status"]), status, SITE_STATUSES)
        if status == "retired":
            reason = require_text(reason, what="retire reason", max_len=300)
            blockers: list[str] = []
            licences = store.all(
                "SELECT * FROM ecology_licences WHERE site_id = ?"
                " AND status = 'active' AND valid_to >= ?",
                (row["id"], on.isoformat()),
            )
            blockers += [f"licence {lic['code']} still runs" for lic in licences]
            planned = store.all(
                "SELECT code FROM ecology_mitigations WHERE site_id = ?"
                " AND status = 'planned'",
                (row["id"],),
            )
            blockers += [f"mitigation {m['code']} is still planned" for m in planned]
            stands = store.all(
                "SELECT code FROM ecology_invasive_stands WHERE site_id = ?"
                " AND status = 'active'",
                (row["id"],),
            )
            blockers += [
                f"invasive stand {s['code']} is not eradicated" for s in stands
            ]
            if blockers:
                raise ConflictError(
                    f"{row['code']} cannot retire: " + "; ".join(blockers)
                )
        store.execute(
            "UPDATE ecology_sites SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            "ecology.site.status",
            "ecology_sites",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason.strip()[:300]},
        )
        return _site_view(store, get_site(store, int(row["id"])), on)


def record_species(
    store: Store,
    actor: str | None,
    site_ref: Ref,
    *,
    species_name: str,
    protected_class: str,
    individual_count: int,
    observed_on: date,
    observer_ref: Ref | None = None,
    evidence_kind: str = "sighting",
    breeding_evidence: bool = False,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    species_name = require_text(species_name, what="species name", max_len=120)
    require_choice(protected_class, RECORD_CLASSES, "protected class")
    require_choice(evidence_kind, EVIDENCE_KINDS, "evidence kind")
    individual_count = require_int_range(
        individual_count, what="individual_count", low=1, high=100_000
    )
    if breeding_evidence and evidence_kind not in BREEDING_EVIDENCE:
        raise ValidationError(
            f"{evidence_kind} evidence shows presence, not breeding;"
            f" breeding evidence is one of {', '.join(BREEDING_EVIDENCE)}"
        )
    on = on or date.today()
    if observed_on > on:
        raise ValidationError("a species record cannot be observed in the future")
    with store.write():
        site = _active_site(store, site_ref, "species recording")
        observer_id = (
            int(get_person(store, observer_ref)["id"])
            if observer_ref is not None
            else None
        )
        code = next_code(store, "ecology_records", "ECR")
        record_id = store.execute(
            "INSERT INTO ecology_records (code, site_id, species_name,"
            " protected_class, individual_count, observed_on, observer_id,"
            " evidence_kind, breeding_evidence, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                species_name,
                protected_class,
                individual_count,
                observed_on.isoformat(),
                observer_id,
                evidence_kind,
                1 if breeding_evidence else 0,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ecology.record.add",
            "ecology_records",
            record_id,
            {
                "code": code,
                "site": site["code"],
                "species_name": species_name,
                "protected_class": protected_class,
            },
        )
        return _record_view(store, get_record(store, record_id))


def add_licence(
    store: Store,
    actor: str | None,
    *,
    authority: str,
    reference: str,
    protected_class: str,
    valid_from: date,
    valid_to: date,
    site_ref: Ref | None = None,
    conditions: str = "",
    fee_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    authority = require_text(authority, what="licensing authority", max_len=120)
    reference = require_text(reference, what="licence reference", max_len=80)
    require_choice(protected_class, PROTECTED_CLASSES, "protected class")
    fee_cents = require_int_range(fee_cents, what="fee_cents", low=0, high=10_000_000)
    if valid_to < valid_from:
        raise ValidationError("a licence cannot expire before it starts")
    on = on or date.today()
    with store.write():
        site_id = (
            int(_active_site(store, site_ref, "licensing")["id"])
            if site_ref is not None
            else None
        )
        if store.one(
            "SELECT id FROM ecology_licences WHERE authority = ?" " AND reference = ?",
            (authority, reference),
        ):
            raise ConflictError(f"{authority} licence {reference} is already recorded")
        overlap = store.one(
            "SELECT code FROM ecology_licences WHERE protected_class = ?"
            " AND status = 'active'"
            " AND ((site_id IS NULL AND ? IS NULL) OR site_id = ?)"
            " AND valid_from <= ? AND valid_to >= ?",
            (
                protected_class,
                site_id,
                site_id,
                valid_to.isoformat(),
                valid_from.isoformat(),
            ),
        )
        if overlap:
            raise ConflictError(
                f"licence {overlap['code']} already covers {protected_class}"
                " for this scope over those dates; renew after it ends"
                " or revoke it first"
            )
        code = next_code(store, "ecology_licences", "ECL")
        licence_id = store.execute(
            "INSERT INTO ecology_licences (code, authority, reference,"
            " protected_class, site_id, valid_from, valid_to, conditions,"
            " fee_cents, status, revoked_on, revoke_reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL, '', ?)",
            (
                code,
                authority,
                reference,
                protected_class,
                site_id,
                valid_from.isoformat(),
                valid_to.isoformat(),
                conditions.strip()[:500],
                fee_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ecology.licence.add",
            "ecology_licences",
            licence_id,
            {"code": code, "protected_class": protected_class, "reference": reference},
        )
        return _licence_view(store, get_licence(store, licence_id), on)


def revoke_licence(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="revoke reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_licence(store, ref)
        if row["status"] == "revoked":
            raise ConflictError(f"licence {row['code']} is already revoked")
        store.execute(
            "UPDATE ecology_licences SET status = 'revoked', revoked_on = ?,"
            " revoke_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "ecology.licence.revoke",
            "ecology_licences",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _licence_view(store, get_licence(store, int(row["id"])), on)


def add_mitigation(
    store: Store,
    actor: str | None,
    site_ref: Ref,
    *,
    kind: str,
    title: str,
    planned_on: date,
    estimated_cost_cents: int,
    licence_ref: Ref | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, MITIGATION_KINDS, "mitigation kind")
    title = require_text(title, what="mitigation title", max_len=120)
    estimated_cost_cents = require_int_range(
        estimated_cost_cents,
        what="estimated_cost_cents",
        low=0,
        high=100_000_000,
    )
    on = on or date.today()
    with store.write():
        site = _active_site(store, site_ref, "mitigation planning")
        licence_id = None
        if licence_ref is not None:
            licence = get_licence(store, licence_ref)
            licence_id = int(licence["id"])
            if licence["status"] == "revoked":
                raise ConflictError(
                    f"licence {licence['code']} is revoked; mitigation"
                    " cannot discharge it"
                )
            if licence["site_id"] is not None and int(licence["site_id"]) != int(
                site["id"]
            ):
                raise ConflictError(
                    f"licence {licence['code']} covers another site,"
                    f" not {site['code']}"
                )
            if str(licence["protected_class"]) not in MITIGATION_LICENCE_CLASSES[kind]:
                raise ValidationError(
                    f"a {kind} does not discharge a"
                    f" {licence['protected_class']} licence"
                )
            if planned_on.isoformat() > str(licence["valid_to"]):
                raise ConflictError(
                    f"planned for {planned_on.isoformat()}, after licence"
                    f" {licence['code']} expires on {licence['valid_to']}"
                )
        code = next_code(store, "ecology_mitigations", "ECM")
        mitigation_id = store.execute(
            "INSERT INTO ecology_mitigations (code, site_id, licence_id,"
            " kind, title, planned_on, completed_on, status,"
            " estimated_cost_cents, actual_cost_cents, cancel_reason,"
            " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, NULL,"
            " 'planned', ?, NULL, '', ?, ?)",
            (
                code,
                site["id"],
                licence_id,
                kind,
                title,
                planned_on.isoformat(),
                estimated_cost_cents,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ecology.mitigation.add",
            "ecology_mitigations",
            mitigation_id,
            {"code": code, "site": site["code"], "kind": kind},
        )
        return _mitigation_view(store, get_mitigation(store, mitigation_id), on)


def set_mitigation_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    actual_cost_cents: int | None = None,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    if actual_cost_cents is not None:
        actual_cost_cents = require_int_range(
            actual_cost_cents, what="actual_cost_cents", low=0, high=100_000_000
        )
    with store.write():
        row = get_mitigation(store, ref)
        check_transition(
            "mitigation action", str(row["status"]), status, MITIGATION_STATUSES
        )
        completed_on: str | None = None
        actual: int | None = None
        cancel_reason = ""
        if status == "completed":
            if row["licence_id"] is not None:
                licence = get_licence(store, int(row["licence_id"]))
                if licence["status"] == "revoked":
                    raise ConflictError(
                        f"licence {licence['code']} is revoked; this"
                        " mitigation no longer discharges anything"
                    )
                if on.isoformat() > str(licence["valid_to"]):
                    raise ConflictError(
                        f"licence {licence['code']} expired on"
                        f" {licence['valid_to']}; mitigation completed"
                        " after expiry does not discharge it"
                    )
            completed_on = on.isoformat()
            actual = (
                actual_cost_cents
                if actual_cost_cents is not None
                else int(row["estimated_cost_cents"])
            )
        if status == "cancelled":
            cancel_reason = require_text(reason, what="cancel reason", max_len=300)
        store.execute(
            "UPDATE ecology_mitigations SET status = ?, completed_on = ?,"
            " actual_cost_cents = ?, cancel_reason = ? WHERE id = ?",
            (status, completed_on, actual, cancel_reason, row["id"]),
        )
        store.audit(
            actor,
            "ecology.mitigation.status",
            "ecology_mitigations",
            int(row["id"]),
            {"code": row["code"], "status": status, "actual_cost_cents": actual},
        )
        return _mitigation_view(store, get_mitigation(store, int(row["id"])), on)


def record_survey(
    store: Store,
    actor: str | None,
    site_ref: Ref,
    *,
    condition_score: int,
    surveyed_on: date,
    surveyor_ref: Ref | None = None,
    method: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    condition_score = require_int_range(
        condition_score, what="condition_score", low=0, high=100
    )
    on = on or date.today()
    if surveyed_on > on:
        raise ValidationError("a condition survey cannot be dated in the future")
    with store.write():
        site = _active_site(store, site_ref, "condition surveying")
        surveyor_id = (
            int(get_person(store, surveyor_ref)["id"])
            if surveyor_ref is not None
            else None
        )
        if store.one(
            "SELECT id FROM ecology_surveys WHERE site_id = ?" " AND surveyed_on = ?",
            (site["id"], surveyed_on.isoformat()),
        ):
            raise ConflictError(
                f"{site['code']} already has a survey on"
                f" {surveyed_on.isoformat()}; one score per day"
            )
        code = next_code(store, "ecology_surveys", "ECS")
        survey_id = store.execute(
            "INSERT INTO ecology_surveys (code, site_id, surveyed_on,"
            " condition_score, surveyor_id, method, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                site["id"],
                surveyed_on.isoformat(),
                condition_score,
                surveyor_id,
                method.strip()[:80],
                notes.strip()[:500],
                now_iso(),
            ),
        )
        # The site's condition and review date always come from its
        # latest survey, so a backdated survey cannot overwrite a
        # newer score.
        latest = store.one(
            "SELECT * FROM ecology_surveys WHERE site_id = ?"
            " ORDER BY surveyed_on DESC, id DESC LIMIT 1",
            (site["id"],),
        )
        if latest is not None:
            latest_on = date.fromisoformat(str(latest["surveyed_on"]))
            store.execute(
                "UPDATE ecology_sites SET condition_score = ?,"
                " management_review_on = ? WHERE id = ?",
                (
                    latest["condition_score"],
                    review_due_on(latest_on).isoformat(),
                    site["id"],
                ),
            )
        store.audit(
            actor,
            "ecology.survey.add",
            "ecology_surveys",
            survey_id,
            {"code": code, "site": site["code"], "condition_score": condition_score},
        )
        row = lookup_code_or_id(store, "ecology_surveys", "code", survey_id)
        if row is None:  # pragma: no cover - just inserted above
            raise NotFoundError(f"no such condition survey: {survey_id!r}")
        return _survey_view(store, row)


def add_invasive_stand(
    store: Store,
    actor: str | None,
    site_ref: Ref,
    *,
    invasive_species: str,
    area_sqm: int,
    discovered_on: date,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(invasive_species, INVASIVE_SPECIES, "invasive species")
    area_sqm = require_int_range(area_sqm, what="area_sqm", low=1, high=1_000_000)
    on = on or date.today()
    if discovered_on > on:
        raise ValidationError("an invasive stand cannot be discovered in the future")
    with store.write():
        site = _active_site(store, site_ref, "invasive recording")
        existing = store.one(
            "SELECT code FROM ecology_invasive_stands WHERE site_id = ?"
            " AND invasive_species = ? AND status = 'active'",
            (site["id"], invasive_species),
        )
        if existing:
            raise ConflictError(
                f"{existing['code']} already tracks {invasive_species}"
                f" at {site['code']}; treat and check that stand"
            )
        code = next_code(store, "ecology_invasive_stands", "ECI")
        stand_id = store.execute(
            "INSERT INTO ecology_invasive_stands (code, site_id,"
            " invasive_species, area_sqm, discovered_on, status, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                site["id"],
                invasive_species,
                area_sqm,
                discovered_on.isoformat(),
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ecology.invasive.add",
            "ecology_invasive_stands",
            stand_id,
            {"code": code, "site": site["code"], "invasive_species": invasive_species},
        )
        return _stand_view(store, get_stand(store, stand_id), on)


def record_treatment(
    store: Store,
    actor: str | None,
    stand_ref: Ref,
    *,
    method: str,
    treated_on: date,
    cost_cents: int,
    contractor: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(method, TREATMENT_METHODS, "treatment method")
    cost_cents = require_int_range(
        cost_cents, what="cost_cents", low=0, high=100_000_000
    )
    on = on or date.today()
    if treated_on > on:
        raise ValidationError("a treatment round cannot be dated in the future")
    with store.write():
        stand = get_stand(store, stand_ref)
        if stand["status"] == "eradicated":
            raise ConflictError(
                f"{stand['code']} is eradicated; a positive check must"
                " reactivate it before more treatment is booked"
            )
        if treated_on.isoformat() < str(stand["discovered_on"]):
            raise ValidationError("a stand cannot be treated before it was found")
        code = next_code(store, "ecology_invasive_treatments", "ECT")
        treatment_id = store.execute(
            "INSERT INTO ecology_invasive_treatments (code, stand_id,"
            " treated_on, method, cost_cents, contractor, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                stand["id"],
                treated_on.isoformat(),
                method,
                cost_cents,
                contractor.strip()[:120],
                notes.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "ecology.invasive.treatment",
            "ecology_invasive_treatments",
            treatment_id,
            {"code": code, "stand": stand["code"], "method": method},
        )
        return _stand_view(store, get_stand(store, int(stand["id"])), on)


def record_invasive_check(
    store: Store,
    actor: str | None,
    stand_ref: Ref,
    *,
    checked_on: date,
    present: bool,
    area_sqm: int | None = None,
    checker_ref: Ref | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if present:
        if area_sqm is None:
            raise ValidationError(
                "a positive check names the area still present, in square metres"
            )
        area_sqm = require_int_range(area_sqm, what="area_sqm", low=1, high=1_000_000)
    elif area_sqm not in (None, 0):
        raise ValidationError("a clear check has no area present")
    on = on or date.today()
    if checked_on > on:
        raise ValidationError("an invasive check cannot be dated in the future")
    with store.write():
        stand = get_stand(store, stand_ref)
        if checked_on.isoformat() < str(stand["discovered_on"]):
            raise ValidationError("a stand cannot be checked before it was found")
        checker_id = (
            int(get_person(store, checker_ref)["id"])
            if checker_ref is not None
            else None
        )
        if store.one(
            "SELECT id FROM ecology_invasive_checks WHERE stand_id = ?"
            " AND checked_on = ?",
            (stand["id"], checked_on.isoformat()),
        ):
            raise ConflictError(
                f"{stand['code']} already has a check on"
                f" {checked_on.isoformat()}; one check per day"
            )
        code = next_code(store, "ecology_invasive_checks", "ECK")
        check_id = store.execute(
            "INSERT INTO ecology_invasive_checks (code, stand_id,"
            " checked_on, present, area_sqm, checker_id, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                stand["id"],
                checked_on.isoformat(),
                1 if present else 0,
                area_sqm if present else 0,
                checker_id,
                notes.strip()[:500],
                now_iso(),
            ),
        )
        # Regrowth after an eradication declaration reopens the
        # stand at once; the book follows the plant, not vice versa.
        regrowth = bool(present and stand["status"] == "eradicated")
        if regrowth:
            store.execute(
                "UPDATE ecology_invasive_stands SET status = 'active'" " WHERE id = ?",
                (stand["id"],),
            )
        store.audit(
            actor,
            "ecology.invasive.check",
            "ecology_invasive_checks",
            check_id,
            {
                "code": code,
                "stand": stand["code"],
                "present": present,
                "regrowth": regrowth,
            },
        )
        return _stand_view(store, get_stand(store, int(stand["id"])), on)


def set_stand_status(
    store: Store,
    actor: str | None,
    ref: Ref,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_stand(store, ref)
        check_transition("invasive stand", str(row["status"]), status, STAND_STATUSES)
        if status == "eradicated":
            reasons = _eradication_reasons(store, row, on)
            if reasons:
                raise ConflictError(
                    f"{row['code']} cannot be declared eradicated: "
                    + "; ".join(reasons)
                )
        if status == "active":
            reason = require_text(reason, what="reactivation reason", max_len=300)
        store.execute(
            "UPDATE ecology_invasive_stands SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "ecology.invasive.status",
            "ecology_invasive_stands",
            int(row["id"]),
            {"code": row["code"], "status": status, "reason": reason.strip()[:300]},
        )
        return _stand_view(store, get_stand(store, int(row["id"])), on)


def _licence_cover(
    store: Store,
    site_id: int,
    protected_class: str,
    starts_on: date,
    ends_on: date,
) -> tuple[dict[str, Any] | None, str]:
    """A licence clearing this class for the whole works, or why none does."""
    licences = store.all(
        "SELECT * FROM ecology_licences WHERE protected_class = ?"
        " AND (site_id IS NULL OR site_id = ?) ORDER BY valid_from, id",
        (protected_class, site_id),
    )
    near_misses: list[str] = []
    for licence in licences:
        if licence["status"] == "revoked":
            near_misses.append(f"licence {licence['code']} was revoked")
            continue
        if (
            str(licence["valid_from"]) > starts_on.isoformat()
            or str(licence["valid_to"]) < ends_on.isoformat()
        ):
            near_misses.append(
                f"licence {licence['code']} runs {licence['valid_from']}"
                f" to {licence['valid_to']}, not the whole works period"
            )
            continue
        pending = store.all(
            "SELECT * FROM ecology_mitigations WHERE licence_id = ?"
            " AND planned_on < ?"
            " AND (status = 'planned'"
            "      OR (status = 'completed' AND completed_on >= ?))",
            (licence["id"], starts_on.isoformat(), starts_on.isoformat()),
        )
        if pending:
            codes = ", ".join(str(m["code"]) for m in pending)
            near_misses.append(
                f"licence {licence['code']} mitigation {codes} was due"
                " before the works start and is not done in time"
            )
            continue
        return licence, ""
    if near_misses:
        return None, "; ".join(near_misses)
    return None, f"no {protected_class} licence covers this site"


def works_clearance(
    store: Store,
    site_ref: Ref,
    *,
    starts_on: date,
    ends_on: date,
    works_kind: str = "groundworks",
) -> dict[str, Any]:
    """May these works go ahead at this site on these dates?

    Disturbing work is blocked by every protected class recorded at
    the site within its lookback whose seasonal window overlaps the
    works, unless a licence covers the class, the site (or the line)
    and the whole period with its pre-works mitigation done; and by
    every invasive stand still active at the site.  Inspection
    disturbs nothing and always clears.  Stale records -- protected
    but outside the lookback -- are reported as warnings, not
    blockers, so the gang knows what used to live there.
    """
    require_choice(works_kind, WORKS_KINDS, "works kind")
    if ends_on < starts_on:
        raise ValidationError("the works end date is before the start date")
    if (ends_on - starts_on).days + 1 > MAX_WORKS_DAYS:
        raise ValidationError(
            f"a clearance check covers at most {MAX_WORKS_DAYS} days of works"
        )
    site = get_site(store, site_ref)
    blockers: list[dict[str, Any]] = []
    licensed: list[dict[str, Any]] = []
    warnings: list[str] = []
    if site["status"] == "retired":
        warnings.append(f"{site['code']} is a retired habitat site")
    if works_kind in DISTURBING_WORKS:
        qualifying = _qualifying_records(store, int(site["id"]), starts_on, ends_on)
        by_class: dict[str, list[dict[str, Any]]] = {}
        for record in qualifying:
            by_class.setdefault(str(record["protected_class"]), []).append(record)
        for protected_class in sorted(by_class):
            windows = restrictions_between(protected_class, starts_on, ends_on)
            if not windows:
                continue
            records = by_class[protected_class]
            species = sorted({str(r["species_name"]) for r in records})
            latest = max(str(r["observed_on"]) for r in records)
            licence, why_not = _licence_cover(
                store, int(site["id"]), protected_class, starts_on, ends_on
            )
            for window in windows:
                entry = {
                    "type": "protected_species",
                    "protected_class": protected_class,
                    "restriction": window["restriction"],
                    "restriction_starts_on": window["starts_on"],
                    "restriction_ends_on": window["ends_on"],
                    "species": species,
                    "latest_record_on": latest,
                    "stand": None,
                    "licence": licence["code"] if licence else None,
                }
                if licence is not None:
                    entry["reason"] = (
                        f"{protected_class} ({', '.join(species)}) under"
                        f" licence {licence['code']}"
                    )
                    licensed.append(entry)
                else:
                    entry["reason"] = (
                        f"{window['restriction']} restricts {protected_class}"
                        f" ({', '.join(species)}, last recorded {latest})"
                        f" and {why_not}"
                    )
                    blockers.append(entry)
        stale = store.all(
            "SELECT DISTINCT protected_class, species_name"
            " FROM ecology_records WHERE site_id = ?"
            " AND protected_class <> 'none' AND observed_on <= ?",
            (site["id"], ends_on.isoformat()),
        )
        fresh = {
            (str(r["protected_class"]), str(r["species_name"])) for r in qualifying
        }
        for row in stale:
            key = (str(row["protected_class"]), str(row["species_name"]))
            if key not in fresh and restrictions_between(key[0], starts_on, ends_on):
                warnings.append(
                    f"{row['species_name']} ({key[0]}) was recorded here"
                    " but outside the lookback; re-survey before works"
                )
        stands = store.all(
            "SELECT * FROM ecology_invasive_stands WHERE site_id = ?"
            " AND status = 'active' ORDER BY code",
            (site["id"],),
        )
        for stand in stands:
            blockers.append(
                {
                    "type": "invasive_stand",
                    "protected_class": None,
                    "restriction": None,
                    "restriction_starts_on": None,
                    "restriction_ends_on": None,
                    "species": [str(stand["invasive_species"])],
                    "latest_record_on": None,
                    "stand": stand["code"],
                    "licence": None,
                    "reason": (
                        f"invasive stand {stand['code']}"
                        f" ({stand['invasive_species']}) is still active;"
                        " soil movement would spread it"
                    ),
                }
            )
    return {
        "site": site["code"],
        "works_kind": works_kind,
        "starts_on": starts_on.isoformat(),
        "ends_on": ends_on.isoformat(),
        "cleared": not blockers,
        "blockers": blockers,
        "licensed": licensed,
        "warnings": warnings,
    }


def restrictions_on(store: Store, *, on: date | None = None) -> list[dict[str, Any]]:
    """Seasonal restrictions in force at active sites on a date."""
    on = on or date.today()
    found: list[dict[str, Any]] = []
    for site in store.all(
        "SELECT * FROM ecology_sites WHERE status = 'active' ORDER BY code"
    ):
        qualifying = _qualifying_records(store, int(site["id"]), on, on)
        by_class: dict[str, list[dict[str, Any]]] = {}
        for record in qualifying:
            by_class.setdefault(str(record["protected_class"]), []).append(record)
        for protected_class in sorted(by_class):
            window = restriction_for(protected_class, on)
            if window is None:
                continue
            licence, _why = _licence_cover(
                store, int(site["id"]), protected_class, on, on
            )
            found.append(
                {
                    "site": site["code"],
                    "protected_class": protected_class,
                    "restriction": window["restriction"],
                    "starts_on": window["starts_on"],
                    "ends_on": window["ends_on"],
                    "species": sorted(
                        {str(r["species_name"]) for r in by_class[protected_class]}
                    ),
                    "licence": licence["code"] if licence else None,
                }
            )
    return found


def list_sites(
    store: Store,
    *,
    habitat_type: str | None = None,
    status: str | None = None,
    station_ref: Ref | None = None,
    section_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    for value, column, choices in (
        (habitat_type, "habitat_type", HABITAT_TYPES),
        (status, "status", tuple(SITE_STATUSES)),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    if station_ref is not None:
        clauses.append("station_id = ?")
        params.append(int(get_station(store, station_ref)["id"]))
    if section_ref is not None:
        clauses.append("section_id = ?")
        params.append(int(get_section(store, section_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM ecology_sites{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_site_view(store, row, on) for row in rows]


def show_site(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_site(store, ref)
    view = _site_view(store, row, on)
    view["records"] = [
        _record_view(store, r)
        for r in store.all(
            "SELECT * FROM ecology_records WHERE site_id = ?"
            " ORDER BY observed_on DESC, id DESC",
            (row["id"],),
        )
    ]
    view["surveys"] = list_surveys(store, row["code"])
    view["mitigations"] = [
        _mitigation_view(store, m, on)
        for m in store.all(
            "SELECT * FROM ecology_mitigations WHERE site_id = ?"
            " ORDER BY planned_on, code",
            (row["id"],),
        )
    ]
    view["invasive_stands"] = [
        _stand_view(store, s, on)
        for s in store.all(
            "SELECT * FROM ecology_invasive_stands WHERE site_id = ?" " ORDER BY code",
            (row["id"],),
        )
    ]
    view["licences"] = [
        _licence_view(store, lic, on)
        for lic in store.all(
            "SELECT * FROM ecology_licences"
            " WHERE site_id IS NULL OR site_id = ? ORDER BY code",
            (row["id"],),
        )
    ]
    return view


def list_records(
    store: Store,
    *,
    site_ref: Ref | None = None,
    protected_class: str | None = None,
    from_on: date | None = None,
    to_on: date | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if site_ref is not None:
        clauses.append("site_id = ?")
        params.append(int(get_site(store, site_ref)["id"]))
    if protected_class is not None:
        require_choice(protected_class, RECORD_CLASSES, "protected class")
        clauses.append("protected_class = ?")
        params.append(protected_class)
    if from_on is not None:
        clauses.append("observed_on >= ?")
        params.append(from_on.isoformat())
    if to_on is not None:
        clauses.append("observed_on <= ?")
        params.append(to_on.isoformat())
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM ecology_records{where}"  # noqa: S608
        " ORDER BY observed_on DESC, code",
        tuple(params),
    )
    return [_record_view(store, row) for row in rows]


def list_licences(
    store: Store,
    *,
    protected_class: str | None = None,
    site_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if protected_class is not None:
        require_choice(protected_class, PROTECTED_CLASSES, "protected class")
        clauses.append("protected_class = ?")
        params.append(protected_class)
    if site_ref is not None:
        clauses.append("(site_id IS NULL OR site_id = ?)")
        params.append(int(get_site(store, site_ref)["id"]))
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM ecology_licences{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_licence_view(store, row, on) for row in rows]


def show_licence(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_licence(store, ref)
    view = _licence_view(store, row, on)
    view["mitigations"] = [
        _mitigation_view(store, m, on)
        for m in store.all(
            "SELECT * FROM ecology_mitigations WHERE licence_id = ?"
            " ORDER BY planned_on, code",
            (row["id"],),
        )
    ]
    return view


def list_mitigations(
    store: Store,
    *,
    site_ref: Ref | None = None,
    status: str | None = None,
    kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if site_ref is not None:
        clauses.append("site_id = ?")
        params.append(int(get_site(store, site_ref)["id"]))
    for value, column, choices in (
        (status, "status", tuple(MITIGATION_STATUSES)),
        (kind, "kind", MITIGATION_KINDS),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM ecology_mitigations{where}"  # noqa: S608
        " ORDER BY planned_on, code",
        tuple(params),
    )
    return [_mitigation_view(store, row, on) for row in rows]


def show_mitigation(
    store: Store, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    return _mitigation_view(store, get_mitigation(store, ref), on)


def list_surveys(store: Store, site_ref: Ref) -> list[dict[str, Any]]:
    site = get_site(store, site_ref)
    rows = store.all(
        "SELECT * FROM ecology_surveys WHERE site_id = ?"
        " ORDER BY surveyed_on DESC, id DESC",
        (site["id"],),
    )
    return [_survey_view(store, row) for row in rows]


def list_stands(
    store: Store,
    *,
    site_ref: Ref | None = None,
    invasive_species: str | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    clauses: list[str] = []
    params: list[Any] = []
    if site_ref is not None:
        clauses.append("site_id = ?")
        params.append(int(get_site(store, site_ref)["id"]))
    for value, column, choices in (
        (invasive_species, "invasive_species", INVASIVE_SPECIES),
        (status, "status", tuple(STAND_STATUSES)),
    ):
        if value is not None:
            require_choice(value, choices, column)
            clauses.append(f"{column} = ?")
            params.append(value)
    where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = store.all(
        f"SELECT * FROM ecology_invasive_stands{where} ORDER BY code",  # noqa: S608
        tuple(params),
    )
    return [_stand_view(store, row, on) for row in rows]


def show_stand(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    row = get_stand(store, ref)
    view = _stand_view(store, row, on)
    view["treatments_detail"] = [
        {
            "code": t["code"],
            "treated_on": t["treated_on"],
            "method": t["method"],
            "cost_cents": t["cost_cents"],
            "contractor": t["contractor"],
            "notes": t["notes"],
        }
        for t in store.all(
            "SELECT * FROM ecology_invasive_treatments WHERE stand_id = ?"
            " ORDER BY treated_on, id",
            (row["id"],),
        )
    ]
    view["checks_detail"] = [
        {
            "code": c["code"],
            "checked_on": c["checked_on"],
            "present": bool(c["present"]),
            "area_sqm": c["area_sqm"],
            "checker": _person_code(store, c["checker_id"]),
            "notes": c["notes"],
        }
        for c in _stand_checks(store, int(row["id"]))
    ]
    return view


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    sites = list_sites(store, status="active", on=on)
    overdue_reviews = [
        {
            "site": s["code"],
            "name": s["name"],
            "habitat_type": s["habitat_type"],
            "management_review_on": s["management_review_on"],
            "days_overdue": (
                (on - date.fromisoformat(str(s["management_review_on"]))).days
                if s["management_review_on"]
                else None
            ),
        }
        for s in sites
        if s["review_overdue"]
    ]
    horizon = (on + timedelta(days=LICENCE_EXPIRY_WARNING_DAYS)).isoformat()
    expiring = [
        {
            "licence": lic["code"],
            "protected_class": lic["protected_class"],
            "site": lic["site"],
            "valid_to": lic["valid_to"],
        }
        for lic in list_licences(store, on=on)
        if lic["status"] == "active" and str(lic["valid_to"]) <= horizon
    ]
    overdue_mitigations = [
        {
            "mitigation": m["code"],
            "site": m["site"],
            "kind": m["kind"],
            "title": m["title"],
            "planned_on": m["planned_on"],
            "licence": m["licence"],
        }
        for m in list_mitigations(store, status="planned", on=on)
        if m["overdue"]
    ]
    stands = list_stands(store, status="active", on=on)
    treatment_due = [
        {
            "stand": s["code"],
            "site": s["site"],
            "invasive_species": s["invasive_species"],
            "last_treated_on": s["last_treated_on"],
            "discovered_on": s["discovered_on"],
        }
        for s in stands
        if s["treatment_due"]
    ]
    ready = [
        {
            "stand": s["code"],
            "site": s["site"],
            "invasive_species": s["invasive_species"],
            "consecutive_clear_checks": s["consecutive_clear_checks"],
            "last_checked_on": s["last_checked_on"],
        }
        for s in stands
        if s["eligible_for_eradication"]
    ]
    return {
        "on": on.isoformat(),
        "overdue_reviews": overdue_reviews,
        "expiring_licences": expiring,
        "overdue_mitigations": overdue_mitigations,
        "invasive_treatment_due": treatment_due,
        "ready_for_eradication": ready,
        "count": (
            len(overdue_reviews)
            + len(expiring)
            + len(overdue_mitigations)
            + len(treatment_due)
            + len(ready)
        ),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    sites = list_sites(store, on=on)
    active = [s for s in sites if s["status"] == "active"]
    by_habitat: dict[str, dict[str, int]] = {}
    for site in active:
        bucket = by_habitat.setdefault(
            str(site["habitat_type"]), {"sites": 0, "area_sqm": 0}
        )
        bucket["sites"] += 1
        bucket["area_sqm"] += int(site["area_sqm"])
    by_band: dict[str, int] = {}
    for site in active:
        band = str(site["condition_band"])
        by_band[band] = by_band.get(band, 0) + 1
    scores = [
        int(s["condition_score"]) for s in active if s["condition_score"] is not None
    ]
    present: dict[tuple[str, str], dict[str, Any]] = {}
    for site in active:
        for record in _qualifying_records(store, int(site["id"]), on, on):
            key = (str(record["species_name"]), str(record["protected_class"]))
            entry = present.setdefault(
                key,
                {
                    "species_name": key[0],
                    "protected_class": key[1],
                    "sites": [],
                    "records": 0,
                    "latest_observed_on": str(record["observed_on"]),
                },
            )
            if site["code"] not in entry["sites"]:
                entry["sites"].append(site["code"])
            entry["records"] += 1
            entry["latest_observed_on"] = max(
                str(entry["latest_observed_on"]), str(record["observed_on"])
            )
    blocked = []
    for site in active:
        clearance = works_clearance(store, str(site["code"]), starts_on=on, ends_on=on)
        if not clearance["cleared"]:
            blocked.append(
                {
                    "site": site["code"],
                    "blockers": len(clearance["blockers"]),
                    "reasons": [b["reason"] for b in clearance["blockers"]],
                }
            )
    stands = list_stands(store, on=on)
    invasive: dict[str, dict[str, Any]] = {}
    invasive_status: dict[str, dict[str, int]] = {}
    for stand in stands:
        species = str(stand["invasive_species"])
        inv_bucket: dict[str, Any] = invasive.setdefault(
            species,
            {"stands": 0, "area_sqm": 0, "current_area_sqm": 0},
        )
        inv_bucket["stands"] = int(inv_bucket["stands"]) + 1
        inv_bucket["area_sqm"] = int(inv_bucket["area_sqm"]) + int(stand["area_sqm"])
        inv_bucket["current_area_sqm"] = int(inv_bucket["current_area_sqm"]) + int(
            stand["current_area_sqm"]
        )
        derived = str(stand["derived_status"])
        by_status = invasive_status.setdefault(species, {})
        by_status[derived] = by_status.get(derived, 0) + 1
        inv_bucket["by_status"] = by_status
    mitigations = list_mitigations(store, on=on)
    licences = list_licences(store, on=on)
    licence_by_status: dict[str, int] = {}
    for licence in licences:
        status = str(licence["status"])
        licence_by_status[status] = licence_by_status.get(status, 0) + 1
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "sites": len(sites),
        "active_sites": len(active),
        "total_area_sqm": sum(int(s["area_sqm"]) for s in active),
        "by_habitat": by_habitat,
        "condition_by_band": by_band,
        "average_condition": (round(sum(scores) / len(scores), 1) if scores else None),
        "species_records": sum(int(s["species_records"]) for s in sites),
        "protected_species_present": sorted(
            present.values(),
            key=lambda e: (str(e["protected_class"]), str(e["species_name"])),
        ),
        "restrictions_active": restrictions_on(store, on=on),
        "sites_blocked": blocked,
        "sites_blocked_count": len(blocked),
        "overdue_reviews": due["overdue_reviews"],
        "invasive_by_species": invasive,
        "invasive_treatment_cost_cents": sum(
            int(s["treatment_cost_cents"]) for s in stands
        ),
        "mitigations_planned": len(
            [m for m in mitigations if m["status"] == "planned"]
        ),
        "mitigations_completed": len(
            [m for m in mitigations if m["status"] == "completed"]
        ),
        "mitigation_estimated_planned_cents": sum(
            int(m["estimated_cost_cents"])
            for m in mitigations
            if m["status"] == "planned"
        ),
        "mitigation_spend_cents": sum(
            int(m["actual_cost_cents"] or 0)
            for m in mitigations
            if m["status"] == "completed"
        ),
        "licences_by_status": licence_by_status,
        "licence_fees_cents": sum(int(lic["fee_cents"]) for lic in licences),
        "attention_count": due["count"],
    }
