"""Lineside vegetation: zones, surveys, clearance and leaf-fall.

The lineside is divided into zones along a section -- a chainage
range on the up side, the down side or both -- and zones on the
same side of the same section may not overlap, so every metre of
boundary belongs to exactly one book entry.  A zone carries its
habitat, its leaf-fall risk and whether protected species are
known there.

Surveys measure what matters to the railway: how close growth has
come to the rail, whether sighting is obstructed and how many
hazardous trees stand in the zone.  The verdict is derived --
growth inside a metre and a half of the rail, or any hazardous
tree, fails; growth inside three metres or obstructed sighting is
advisory -- and an infringement stands until a later survey clears
it, however much work has been done in between.  Surveys fall due
yearly, twice a year where leaf-fall risk is high.

Clearance work is planned with a lead or a contractor.  Felling,
hedge-laying and clearance inside the nesting season, and any such
work where protected species are known, needs a named nesting
check before it is planned.  Completing work does not clear an
infringement by itself: the zone then owes a re-survey, and the
due list says so until one lands.

Leaf-fall adhesion risk is derived per section for the season:
high-risk zones whose latest survey infringes or carries hazardous
trees put the section at high risk with a recommended speed cap,
so the operating department sees the same book the lineside gang
works from.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_money, normalize_code, require_int_range, require_text

SIDES = ("up", "down", "both")
HABITATS = ("lineside", "embankment", "cutting", "woodland", "hedgerow")
LEAF_RISKS = ("low", "medium", "high")
ZONE_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": ("active",),
}
WORK_KINDS = ("clearance", "flail", "tree_fell", "hedge_lay", "leaf_clearance")
# Work that disturbs nesting birds and protected species.
DISTURBING_KINDS = ("clearance", "tree_fell", "hedge_lay")
WORK_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
INFRINGE_MM = 1500
ADVISORY_MM = 3000
SURVEY_INTERVAL_DAYS = {"low": 365, "medium": 365, "high": 182}
# Nesting season and leaf-fall season, as (month, day) bounds.
NESTING = ((3, 1), (8, 31))
LEAF_FALL = ((9, 15), (12, 15))
LEAF_SPEED_CAPS = {"high": 25, "medium": 40}


def _in_season(on: date, season: tuple[tuple[int, int], tuple[int, int]]) -> bool:
    return season[0] <= (on.month, on.day) <= season[1]


def get_zone(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "vegetation_zones",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such vegetation zone: {ref!r}")
    return row


def _latest_survey(store: Store, zone_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT s.*, p.code AS surveyor_code FROM vegetation_surveys s"
        " JOIN people p ON p.id = s.surveyor_id"
        " WHERE s.zone_id = ? ORDER BY s.on_date DESC, s.id DESC",
        (zone_id,),
    )


def _view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    section = get_section(store, int(row["section_id"]))
    survey = _latest_survey(store, int(row["id"]))
    interval = SURVEY_INTERVAL_DAYS[str(row["leaf_fall_risk"])]
    base = (
        date.fromisoformat(str(survey["on_date"]))
        if survey
        else date.fromisoformat(str(row["registered_on"]))
    )
    due_on = base + timedelta(days=interval)
    worked_since = store.one(
        "SELECT code FROM vegetation_works WHERE zone_id = ?"
        " AND status = 'completed' AND completed_on > ?"
        " ORDER BY completed_on DESC",
        (row["id"], survey["on_date"] if survey else "0000-01-01"),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "section": section["code"],
        "from_m": row["from_m"],
        "to_m": row["to_m"],
        "side": row["side"],
        "habitat": row["habitat"],
        "leaf_fall_risk": row["leaf_fall_risk"],
        "protected_species": bool(row["protected_species"]),
        "status": row["status"],
        "registered_on": row["registered_on"],
        "last_survey": (
            {
                "code": survey["code"],
                "on": survey["on_date"],
                "surveyor": survey["surveyor_code"],
                "clearance_mm": survey["clearance_mm"],
                "sighting_obstructed": bool(survey["sighting_obstructed"]),
                "hazardous_trees": survey["hazardous_trees"],
                "verdict": survey["verdict"],
            }
            if survey
            else None
        ),
        "infringing": bool(survey and survey["clearance_mm"] < INFRINGE_MM),
        "survey_due_on": due_on.isoformat(),
        "survey_overdue": row["status"] == "active" and due_on < on,
        "awaiting_resurvey": worked_since["code"] if worked_since else None,
    }


def add_zone(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    section_ref: str | int,
    from_m: int,
    to_m: int,
    side: str = "both",
    habitat: str = "lineside",
    leaf_fall_risk: str = "low",
    protected_species: bool = False,
    registered_on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="zone code")
    name = require_text(name, what="zone name", max_len=120)
    if side not in SIDES:
        raise ValidationError(f"side must be one of {', '.join(SIDES)}")
    if habitat not in HABITATS:
        raise ValidationError(f"habitat must be one of {', '.join(HABITATS)}")
    if leaf_fall_risk not in LEAF_RISKS:
        raise ValidationError(f"leaf-fall risk must be one of {', '.join(LEAF_RISKS)}")
    require_int_range(from_m, what="from chainage", low=0, high=10_000_000)
    require_int_range(to_m, what="to chainage", low=0, high=10_000_000)
    if to_m <= from_m:
        raise ValidationError("a zone must run from a lower to a higher chainage")
    registered_on = registered_on or date.today()
    with store.write():
        section = get_section(store, section_ref)
        ends = [
            get_station(store, int(section["from_station_id"])),
            get_station(store, int(section["to_station_id"])),
        ]
        low = min(int(s["milepost_m"]) for s in ends)
        high = max(int(s["milepost_m"]) for s in ends)
        if from_m < low or to_m > high:
            raise ConflictError(
                f"chainage {from_m}-{to_m}m is not on section"
                f" {section['code']} ({low}-{high}m)"
            )
        if store.one("SELECT id FROM vegetation_zones WHERE code = ?", (code,)):
            raise ConflictError(f"vegetation zone {code} already exists")
        clash = store.one(
            "SELECT code FROM vegetation_zones WHERE section_id = ?"
            " AND status = 'active' AND (side = ? OR side = 'both' OR ? = 'both')"
            " AND from_m < ? AND ? < to_m",
            (section["id"], side, side, to_m, from_m),
        )
        if clash is not None:
            raise ConflictError(
                f"zone {clash['code']} already covers part of that"
                f" chainage on the {side} side of {section['code']}"
            )
        zone_id = store.execute(
            "INSERT INTO vegetation_zones (code, name, section_id, from_m,"
            " to_m, side, habitat, leaf_fall_risk, protected_species, status,"
            " registered_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                name,
                section["id"],
                from_m,
                to_m,
                side,
                habitat,
                leaf_fall_risk,
                1 if protected_species else 0,
                registered_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "vegetation.zone.add",
            "vegetation_zone",
            zone_id,
            {"code": code, "section": section["code"]},
        )
        return _view(store, get_zone(store, zone_id), registered_on)


def set_zone_status(
    store: Store,
    actor: str | None,
    ref: str | int,
    status: str,
    *,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_zone(store, ref)
        check_transition("vegetation zone", str(row["status"]), status, ZONE_STATUSES)
        if status == "retired":
            planned = store.one(
                "SELECT code FROM vegetation_works WHERE zone_id = ?"
                " AND status = 'planned'",
                (row["id"],),
            )
            if planned is not None:
                raise ConflictError(
                    f"{row['code']} has planned work {planned['code']};"
                    " finish or cancel it before retiring the zone"
                )
        store.execute(
            "UPDATE vegetation_zones SET status = ? WHERE id = ?",
            (status, row["id"]),
        )
        store.audit(
            actor,
            "vegetation.zone.status",
            "vegetation_zone",
            int(row["id"]),
            {"code": row["code"], "status": status},
        )
        return _view(store, get_zone(store, int(row["id"])), on)


def record_survey(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    surveyor_ref: str | int,
    clearance_mm: int,
    sighting_obstructed: bool = False,
    hazardous_trees: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(clearance_mm, what="clearance", low=0, high=100_000)
    require_int_range(hazardous_trees, what="hazardous trees", low=0, high=1000)
    with store.write():
        row = get_zone(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"zone {row['code']} is {row['status']}")
        if on < date.fromisoformat(str(row["registered_on"])):
            raise ValidationError("a survey cannot predate registration")
        surveyor = get_person(store, surveyor_ref)
        if surveyor["status"] != "active":
            raise ConflictError(f"surveyor {surveyor['code']} is not active")
        if clearance_mm < INFRINGE_MM or hazardous_trees > 0:
            verdict = "fail"
        elif clearance_mm < ADVISORY_MM or sighting_obstructed:
            verdict = "advisory"
        else:
            verdict = "pass"
        code = next_code(store, "vegetation_surveys", "VSU")
        store.execute(
            "INSERT INTO vegetation_surveys (code, zone_id, surveyor_id,"
            " on_date, clearance_mm, sighting_obstructed, hazardous_trees,"
            " verdict, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                surveyor["id"],
                on.isoformat(),
                clearance_mm,
                1 if sighting_obstructed else 0,
                hazardous_trees,
                verdict,
                note.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "vegetation.survey",
            "vegetation_zone",
            int(row["id"]),
            {"code": row["code"], "survey": code, "verdict": verdict},
        )
        view = _view(store, get_zone(store, int(row["id"])), on)
        view["survey"] = {"code": code, "verdict": verdict, "on": on.isoformat()}
        return view


def plan_work(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    description: str,
    planned_on: date,
    lead_ref: str | int | None = None,
    contractor: str = "",
    nesting_check_by_ref: str | int | None = None,
    survey_ref: str | int | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    if kind not in WORK_KINDS:
        raise ValidationError(f"work kind must be one of {', '.join(WORK_KINDS)}")
    description = require_text(description, what="work description", max_len=300)
    if (lead_ref is None) == (not contractor.strip()):
        raise ValidationError("name exactly one of a lead person or a contractor")
    with store.write():
        row = get_zone(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"zone {row['code']} is {row['status']}")
        needs_check = kind in DISTURBING_KINDS and (
            _in_season(planned_on, NESTING) or bool(row["protected_species"])
        )
        check_by_id = None
        if nesting_check_by_ref is not None:
            checker = get_person(store, nesting_check_by_ref)
            if checker["status"] != "active":
                raise ConflictError(f"{checker['code']} is not active")
            check_by_id = int(checker["id"])
        elif needs_check:
            reason = (
                "protected species are known there"
                if row["protected_species"]
                else "the planned day is in the nesting season"
            )
            raise ConflictError(
                f"{kind} work on {row['code']} needs a named nesting"
                f" check first: {reason}"
            )
        survey_id = None
        if survey_ref is not None:
            survey = lookup_code_or_id(
                store,
                "vegetation_surveys",
                "code",
                survey_ref,
                normalize=lambda v: v.strip().upper(),
            )
            if survey is None:
                raise NotFoundError(f"no such vegetation survey: {survey_ref!r}")
            if int(survey["zone_id"]) != int(row["id"]):
                raise ConflictError(
                    f"survey {survey['code']} was not of zone {row['code']}"
                )
            survey_id = int(survey["id"])
        lead_id = None
        if lead_ref is not None:
            lead = get_person(store, lead_ref)
            if lead["status"] != "active":
                raise ConflictError(f"lead {lead['code']} is not active")
            lead_id = int(lead["id"])
        code = next_code(store, "vegetation_works", "VWK")
        store.execute(
            "INSERT INTO vegetation_works (code, zone_id, survey_id, lead_id,"
            " contractor, nesting_check_by_id, kind, description, planned_on,"
            " status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
            (
                code,
                row["id"],
                survey_id,
                lead_id,
                contractor.strip()[:120],
                check_by_id,
                kind,
                description,
                planned_on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "vegetation.work.plan",
            "vegetation_zone",
            int(row["id"]),
            {"code": row["code"], "work": code, "kind": kind},
        )
        view = _view(store, get_zone(store, int(row["id"])), planned_on)
        view["work"] = {
            "code": code,
            "kind": kind,
            "status": "planned",
            "planned_on": planned_on.isoformat(),
        }
        return view


def _get_work(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "vegetation_works",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such vegetation work: {ref!r}")
    return row


def complete_work(
    store: Store,
    actor: str | None,
    work_ref: str | int,
    *,
    completed_by_ref: str | int,
    cost_cents: int = 0,
    on: date | None = None,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(cost_cents, what="work cost", low=0, high=10**10)
    with store.write():
        work = _get_work(store, work_ref)
        check_transition(
            "vegetation work", str(work["status"]), "completed", WORK_STATUSES
        )
        if on < date.fromisoformat(str(work["planned_on"])):
            raise ValidationError("work cannot complete before its planned day")
        person = get_person(store, completed_by_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is not active")
        store.execute(
            "UPDATE vegetation_works SET status = 'completed', completed_on = ?,"
            " completed_by_id = ?, cost_cents = ?, outcome_note = ? WHERE id = ?",
            (on.isoformat(), person["id"], cost_cents, note.strip()[:300], work["id"]),
        )
        store.audit(
            actor,
            "vegetation.work.complete",
            "vegetation_zone",
            int(work["zone_id"]),
            {"work": work["code"], "cost_cents": cost_cents},
        )
        view = _view(store, get_zone(store, int(work["zone_id"])), on)
        view["work"] = {
            "code": work["code"],
            "status": "completed",
            "cost": format_money(cost_cents),
            "cost_cents": cost_cents,
        }
        return view


def cancel_work(
    store: Store, actor: str | None, work_ref: str | int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="cancellation note", max_len=300)
    with store.write():
        work = _get_work(store, work_ref)
        check_transition(
            "vegetation work", str(work["status"]), "cancelled", WORK_STATUSES
        )
        store.execute(
            "UPDATE vegetation_works SET status = 'cancelled',"
            " outcome_note = ? WHERE id = ?",
            (note, work["id"]),
        )
        store.audit(
            actor,
            "vegetation.work.cancel",
            "vegetation_zone",
            int(work["zone_id"]),
            {"work": work["code"], "note": note},
        )
        view = _view(store, get_zone(store, int(work["zone_id"])), date.today())
        view["work"] = {"code": work["code"], "status": "cancelled"}
        return view


def list_zones(
    store: Store,
    *,
    section_ref: str | int | None = None,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None and status not in ZONE_STATUSES:
        raise ValidationError(f"status must be one of {', '.join(ZONE_STATUSES)}")
    sql = "SELECT * FROM vegetation_zones WHERE 1 = 1"
    params: list[Any] = []
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY section_id, from_m, code"
    return [_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_zone(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _view(store, get_zone(store, ref), on or date.today())


def section_leaf_risk(
    store: Store, section_ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    """Derived leaf-fall adhesion risk over a section for a date."""
    on = on or date.today()
    section = get_section(store, section_ref)
    views = [
        v
        for v in list_zones(store, section_ref=section["id"], on=on)
        if v["status"] == "active"
    ]
    in_season = _in_season(on, LEAF_FALL)
    level = "low"
    drivers: list[str] = []
    if in_season:
        for view in views:
            survey = view["last_survey"]
            bad = bool(
                view["infringing"] or (survey and int(survey["hazardous_trees"]) > 0)
            )
            if view["leaf_fall_risk"] == "high" and bad:
                level = "high"
                drivers.append(str(view["code"]))
            elif view["leaf_fall_risk"] in ("high", "medium") and level != "high":
                level = "medium"
                drivers.append(str(view["code"]))
    return {
        "section": section["code"],
        "on": on.isoformat(),
        "in_leaf_fall_season": in_season,
        "risk": level,
        "recommended_speed_cap_kmh": LEAF_SPEED_CAPS.get(level),
        "driving_zones": drivers,
        "zones": [v["code"] for v in views],
    }


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = [v for v in list_zones(store, on=on) if v["status"] == "active"]
    sections = sorted({str(v["section"]) for v in views})
    return {
        "on": on.isoformat(),
        "survey_overdue": [
            {"zone": v["code"], "due_on": v["survey_due_on"]}
            for v in views
            if v["survey_overdue"]
        ],
        "infringing": [
            {"zone": v["code"], "clearance_mm": v["last_survey"]["clearance_mm"]}
            for v in views
            if v["infringing"] and v["last_survey"]
        ],
        "hazardous_trees": [
            {"zone": v["code"], "trees": v["last_survey"]["hazardous_trees"]}
            for v in views
            if v["last_survey"] and int(v["last_survey"]["hazardous_trees"]) > 0
        ],
        "awaiting_resurvey": [
            {"zone": v["code"], "work": v["awaiting_resurvey"]}
            for v in views
            if v["awaiting_resurvey"]
        ],
        "leaf_risk": [
            section_leaf_risk(store, code, on=on)
            for code in sections
            if section_leaf_risk(store, code, on=on)["risk"] != "low"
        ],
        "never_surveyed": [v["code"] for v in views if v["last_survey"] is None],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    views = list_zones(store, on=on)
    by_habitat: dict[str, int] = {}
    for view in views:
        habitat = str(view["habitat"])
        by_habitat[habitat] = by_habitat.get(habitat, 0) + 1
    works = store.one(
        "SELECT COALESCE(SUM(cost_cents), 0) AS spend,"
        " SUM(CASE WHEN status = 'planned' THEN 1 ELSE 0 END) AS planned"
        " FROM vegetation_works"
    )
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "zones": len(views),
        "by_habitat": by_habitat,
        "chainage_m": sum(int(v["to_m"]) - int(v["from_m"]) for v in views),
        "infringing": due["infringing"],
        "hazardous_trees": due["hazardous_trees"],
        "survey_overdue": due["survey_overdue"],
        "awaiting_resurvey": due["awaiting_resurvey"],
        "leaf_risk": due["leaf_risk"],
        "work_spend_cents": int(works["spend"]) if works else 0,
        "work_spend": format_money(int(works["spend"]) if works else 0),
        "planned_works": int(works["planned"] or 0) if works else 0,
    }
