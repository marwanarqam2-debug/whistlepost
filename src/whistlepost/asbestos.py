"""Asbestos register and management for stock and buildings.

Heritage carriages, locomotive lagging, station roofs and signal
boxes were built in an age that used asbestos freely, so the railway
keeps a register of where it is, how dangerous each find is, what is
being done about it, and whether intrusive work may go ahead near it.

A *survey* is commissioned against one location -- a station,
locomotive, vehicle or structure row, or a free-text building -- and
runs ``commissioned -> in_progress -> reported -> closed`` (it may
instead be cancelled before it is reported).  Survey kinds matter:
a management survey may close with materials left in place under a
management plan, but a refurbishment or demolition survey may only
close once nothing asbestos-containing remains present, because the
works it enables will disturb whatever is there.  Closing is a
second-person act: neither the surveyor nor the commissioner may
close their own survey, every present material must have been
priority-assessed, and every present material needs a management
action on record.

*Materials* are recorded only while their survey is in progress.
Each carries a product kind, fibre kind, extent, condition, surface
treatment and accessibility, and is either ``confirmed`` or
``presumed`` (an unknown fibre is presumed and scored as the worst
case until a sample says otherwise).  The material assessment score
is derived, never asserted, from product, fibre, condition and
surface tables in the spirit of HSG264; the priority assessment
(occupancy, activity, exposure, maintenance, each 0-3) is optional
at recording time, and a material without it is *unassessed*.
Material plus priority gives a combined risk band, which derives
the recommended action and the reinspection interval, so the next
due date is always computed from the last inspection, never stored.
Samples can confirm a presumed material (updating its fibre) or
come back ``none_detected``; downgrading a material to
not-asbestos then needs that sample reference and a different actor
from both the sampler and whoever recorded the material.

Management *actions* (monitor, encapsulate, enclose, remove,
restrict access) carry an owner and due date; overdue is derived.
Encapsulation seals the surface and enclosure makes the material
inaccessible, both re-deriving its score.  A remove action cannot
be ticked off by hand: it completes only through a removal job.
*Reinspections* record condition change with history kept and the
score recomputed.  *Removal jobs* enforce the licensed-work rules:
licensable materials (friable products, amphibole board, or a high
material score) need a licensed contractor with a licence
reference, notification at least fourteen days before the planned
start, and an enclosure to start; completion needs a clearance
certificate, a passed air test, a waste consignment reference and
the cost, and only then is the material marked removed.

``permit_check`` is the gate other work can call before intrusive
work at a location: it is blocked by the absence of a reported
survey, unassessed presumed materials, overdue actions on
high-risk materials, a restriction of access in force, or a removal
enclosure currently up, and it warns about the rest.
"""

from __future__ import annotations

import calendar
from datetime import date, timedelta
from typing import Any

from .errors import ConflictError, NotFoundError, TransitionError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, lookup_code_or_id, next_code, now_iso
from .structures import get_structure
from .values import format_money, require_choice, require_int_range, require_text

Ref = str | int

SURVEY_KINDS = ("management", "refurbishment", "demolition")
LOCATION_KINDS = ("station", "locomotive", "vehicle", "structure", "building")
PRODUCT_KINDS = (
    "lagging",
    "sprayed_coating",
    "loose_fill",
    "insulation_board",
    "gasket",
    "rope_seal",
    "cement_sheet",
    "floor_tile",
    "textured_coating",
    "bitumen_felt",
)
FIBRE_KINDS = ("chrysotile", "amosite", "crocidolite", "unknown_presumed")
IDENTIFICATIONS = ("confirmed", "presumed")
CONDITIONS = ("good", "minor_damage", "damaged", "badly_damaged")
SURFACE_TREATMENTS = ("sealed", "painted", "unsealed", "exposed_friable")
ACCESSIBILITIES = ("accessible", "occasional", "restricted", "inaccessible")
EXTENT_UNITS = ("m2", "m3", "m", "item")
ACTION_KINDS = ("monitor", "encapsulate", "enclose", "remove", "restrict_access")
SAMPLE_RESULTS = ("chrysotile", "amosite", "crocidolite", "none_detected")
RISK_BANDS = ("low", "medium", "high", "very_high")
SURVEY_STATUSES: dict[str, tuple[str, ...]] = {
    "commissioned": ("in_progress", "cancelled"),
    "in_progress": ("reported", "cancelled"),
    "reported": ("closed",),
    "closed": (),
    "cancelled": (),
}
ACTION_STATUSES: dict[str, tuple[str, ...]] = {
    "open": ("in_progress", "done", "cancelled"),
    "in_progress": ("done", "cancelled"),
    "done": (),
    "cancelled": (),
}
REMOVAL_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("in_progress", "cancelled"),
    "in_progress": ("completed",),
    "completed": (),
    "cancelled": (),
}
# Material assessment tables (HSG264 in spirit): friable, damaged,
# unsealed amphibole scores highest; bonded chrysotile lowest.  An
# unknown fibre is presumed crocidolite until sampled.
PRODUCT_SCORES = {
    "sprayed_coating": 3,
    "lagging": 3,
    "loose_fill": 3,
    "insulation_board": 2,
    "gasket": 2,
    "rope_seal": 2,
    "cement_sheet": 1,
    "floor_tile": 1,
    "textured_coating": 1,
    "bitumen_felt": 1,
}
FIBRE_SCORES = {
    "chrysotile": 1,
    "amosite": 2,
    "crocidolite": 3,
    "unknown_presumed": 3,
}
CONDITION_SCORES = {"good": 0, "minor_damage": 1, "damaged": 2, "badly_damaged": 3}
SURFACE_SCORES = {"sealed": 0, "painted": 1, "unsealed": 2, "exposed_friable": 3}
PRIORITY_FACTORS = ("occupancy", "activity", "exposure", "maintenance")
# Combined band -> months between reinspections.  Unassessed
# materials are chased monthly until somebody scores them.
REINSPECTION_MONTHS = {"very_high": 3, "high": 6, "medium": 12, "low": 24}
UNASSESSED_MONTHS = 1
LICENSABLE_PRODUCTS = ("lagging", "sprayed_coating", "loose_fill")
NOTIFICATION_LEAD_DAYS = 14
STALE_SURVEY_DAYS = 60
UNASSESSED_CHASE_DAYS = 30
_LOCATION_FK = {
    "station": "station_id",
    "locomotive": "locomotive_id",
    "vehicle": "vehicle_id",
    "structure": "structure_id",
}


def add_months(day: date, months: int) -> date:
    """Same day ``months`` later, clamped to the month's last day."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def material_score(
    product_kind: str, fibre_kind: str, condition: str, surface_treatment: str
) -> int:
    """Derived material assessment score, 2 (bonded, sound) to 12."""
    require_choice(product_kind, PRODUCT_KINDS, "product kind")
    require_choice(fibre_kind, FIBRE_KINDS, "fibre kind")
    require_choice(condition, CONDITIONS, "condition")
    require_choice(surface_treatment, SURFACE_TREATMENTS, "surface treatment")
    return (
        PRODUCT_SCORES[product_kind]
        + FIBRE_SCORES[fibre_kind]
        + CONDITION_SCORES[condition]
        + SURFACE_SCORES[surface_treatment]
    )


def material_band(score: int) -> str:
    """Band for a material score alone (HSG264 thresholds)."""
    if score >= 10:
        return "high"
    if score >= 7:
        return "medium"
    if score >= 5:
        return "low"
    return "very_low"


def priority_score(
    occupancy: int, activity: int, exposure: int, maintenance: int
) -> int:
    """Derived priority assessment score, 0 to 12."""
    total = 0
    for name, value in zip(
        PRIORITY_FACTORS, (occupancy, activity, exposure, maintenance), strict=True
    ):
        total += require_int_range(value, what=name, low=0, high=3)
    return total


def priority_band(score: int) -> str:
    if score >= 9:
        return "high"
    if score >= 6:
        return "medium"
    if score >= 3:
        return "low"
    return "very_low"


def risk_band(combined: int) -> str:
    """Combined material + priority band driving management."""
    if combined >= 18:
        return "very_high"
    if combined >= 13:
        return "high"
    if combined >= 8:
        return "medium"
    return "low"


def is_licensable(product_kind: str, fibre_kind: str, score: int) -> bool:
    """Whether removal is licensed work.

    Friable products are always licensable, as is amphibole
    insulation board; anything scoring 10+ on the material
    assessment is treated as licensable whatever it is made of.
    """
    if product_kind in LICENSABLE_PRODUCTS:
        return True
    if product_kind == "insulation_board" and fibre_kind in (
        "amosite",
        "crocidolite",
        "unknown_presumed",
    ):
        return True
    return score >= 10


def recommended_action(band: str | None) -> str:
    """Management action the combined band points at."""
    return {
        "very_high": "remove",
        "high": "remove",
        "medium": "encapsulate",
        "low": "monitor",
        None: "assess",
    }[band]


def scoring_table() -> dict[str, Any]:
    """The whole scoring scheme, for display before recording finds."""
    return {
        "product_scores": dict(PRODUCT_SCORES),
        "fibre_scores": dict(FIBRE_SCORES),
        "condition_scores": dict(CONDITION_SCORES),
        "surface_scores": dict(SURFACE_SCORES),
        "priority_factors": list(PRIORITY_FACTORS),
        "reinspection_months": dict(REINSPECTION_MONTHS),
        "unassessed_months": UNASSESSED_MONTHS,
        "licensable_products": list(LICENSABLE_PRODUCTS),
        "notification_lead_days": NOTIFICATION_LEAD_DAYS,
    }


def _get(store: Store, table: str, ref: Ref, what: str) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, table, "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such {what}: {ref!r}")
    return row


def get_survey(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "asbestos_surveys", ref, "asbestos survey")


def get_material(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "asbestos_materials", ref, "asbestos material")


def get_action(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "asbestos_actions", ref, "asbestos action")


def get_removal(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "asbestos_removals", ref, "asbestos removal")


def _parse(text: Any) -> date:
    return date.fromisoformat(str(text))


def _resolve_location(
    store: Store, kind: str, ref: Ref | None, label: str
) -> tuple[dict[str, int | None], str]:
    """Validate a location; return (FK columns, label snapshot)."""
    require_choice(kind, LOCATION_KINDS, "location kind")
    columns: dict[str, int | None] = {column: None for column in _LOCATION_FK.values()}
    if kind == "building":
        if ref is not None:
            raise ValidationError("a building location is free text; give --label")
        return columns, require_text(label, what="building label", max_len=160)
    if ref is None:
        raise ValidationError(f"a {kind} location needs a reference")
    if kind == "station":
        row = get_station(store, ref)
        snapshot = str(row["name"])
    elif kind == "locomotive":
        row = get_locomotive(store, ref)
        snapshot = str(row["name"] or row["number"])
    elif kind == "vehicle":
        row = get_vehicle(store, ref)
        snapshot = str(row["number"])
    else:
        row = get_structure(store, ref)
        snapshot = str(row["name"])
    columns[_LOCATION_FK[kind]] = int(row["id"])
    return columns, require_text(
        label.strip() or snapshot, what="location label", max_len=160
    )


def _location_ref(store: Store, row: dict[str, Any]) -> str | None:
    kind = str(row["location_kind"])
    column = _LOCATION_FK.get(kind)
    if column is None or row[column] is None:
        return None
    table, field = {
        "station": ("stations", "code"),
        "locomotive": ("locomotives", "number"),
        "vehicle": ("vehicles", "number"),
        "structure": ("structures", "code"),
    }[kind]
    found = store.one(
        f"SELECT {field} AS ref FROM {table} WHERE id = ?",  # noqa: S608
        (row[column],),
    )
    return str(found["ref"]) if found else None


def _surveys_at(
    store: Store, kind: str, columns: dict[str, int | None], label: str
) -> list[dict[str, Any]]:
    if kind == "building":
        return store.all(
            "SELECT * FROM asbestos_surveys WHERE location_kind = 'building'"
            " AND lower(location_label) = lower(?) ORDER BY id",
            (label,),
        )
    column = _LOCATION_FK[kind]
    return store.all(
        f"SELECT * FROM asbestos_surveys WHERE {column} = ? ORDER BY id",  # noqa: S608
        (columns[column],),
    )


def _materials_of(store: Store, survey_id: int) -> list[dict[str, Any]]:
    return store.all(
        "SELECT * FROM asbestos_materials WHERE survey_id = ? ORDER BY code",
        (survey_id,),
    )


def _scores(row: dict[str, Any]) -> dict[str, Any]:
    """Every derived score for a material row, in one place."""
    score = material_score(
        str(row["product_kind"]),
        str(row["fibre_kind"]),
        str(row["condition"]),
        str(row["surface_treatment"]),
    )
    assessed = row["occupancy"] is not None
    priority = (
        priority_score(
            int(row["occupancy"]),
            int(row["activity"]),
            int(row["exposure"]),
            int(row["maintenance"]),
        )
        if assessed
        else None
    )
    combined = score + priority if priority is not None else None
    band = risk_band(combined) if combined is not None else None
    return {
        "material_score": score,
        "material_band": material_band(score),
        "priority_score": priority,
        "priority_band": priority_band(priority) if priority is not None else None,
        "combined_score": combined,
        "risk_band": band,
        "assessed": assessed,
        "licensable": is_licensable(
            str(row["product_kind"]), str(row["fibre_kind"]), score
        ),
        "recommended_action": recommended_action(band),
        "reinspection_months": (
            REINSPECTION_MONTHS[band] if band else UNASSESSED_MONTHS
        ),
    }


def _next_due(row: dict[str, Any], scores: dict[str, Any]) -> date | None:
    if row["status"] != "present":
        return None
    base = _parse(row["last_inspected_on"])
    if row["assessed_on"]:
        base = max(base, _parse(row["assessed_on"]))
    return add_months(base, int(scores["reinspection_months"]))


def _material_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = False
) -> dict[str, Any]:
    survey = get_survey(store, int(row["survey_id"]))
    scores = _scores(row)
    due = _next_due(row, scores)
    extent = int(row["extent_hundredths"])
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "survey": survey["code"],
        "survey_kind": survey["kind"],
        "location_kind": survey["location_kind"],
        "location_ref": _location_ref(store, survey),
        "location_label": survey["location_label"],
        "product_kind": row["product_kind"],
        "fibre_kind": row["fibre_kind"],
        "identification": row["identification"],
        "location_detail": row["location_detail"],
        "extent_hundredths": extent,
        "extent": f"{extent / 100:g} {row['extent_unit']}",
        "extent_unit": row["extent_unit"],
        "condition": row["condition"],
        "surface_treatment": row["surface_treatment"],
        "accessibility": row["accessibility"],
        "occupancy": row["occupancy"],
        "activity": row["activity"],
        "exposure": row["exposure"],
        "maintenance": row["maintenance"],
        "status": row["status"],
        "assessed_on": row["assessed_on"],
        "last_inspected_on": row["last_inspected_on"],
        "next_reinspection_due": due.isoformat() if due else None,
        "reinspection_overdue": bool(due and due < on),
        "days_overdue": (on - due).days if due and due < on else 0,
        "removed_on": row["removed_on"],
        "downgraded_on": row["downgraded_on"],
        "recorded_by": row["recorded_by"],
        "notes": row["notes"],
    }
    view.update(scores)
    if detail:
        view["samples"] = [
            _sample_view(item)
            for item in store.all(
                "SELECT * FROM asbestos_samples WHERE material_id = ?"
                " ORDER BY sampled_on, id",
                (row["id"],),
            )
        ]
        view["actions"] = [
            _action_view(item, on)
            for item in store.all(
                "SELECT * FROM asbestos_actions WHERE material_id = ?"
                " ORDER BY due_on, id",
                (row["id"],),
            )
        ]
        view["reinspections"] = [
            _reinspection_view(item)
            for item in store.all(
                "SELECT * FROM asbestos_reinspections WHERE material_id = ?"
                " ORDER BY inspected_on, id",
                (row["id"],),
            )
        ]
        view["removals"] = [
            _removal_view(store, item, on)
            for item in store.all(
                "SELECT * FROM asbestos_removals WHERE material_id = ?"
                " ORDER BY planned_start_on, id",
                (row["id"],),
            )
        ]
    return view


def _survey_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = False
) -> dict[str, Any]:
    materials = _materials_of(store, int(row["id"]))
    present = [m for m in materials if m["status"] == "present"]
    bands: dict[str, int] = {}
    for item in present:
        band = _scores(item)["risk_band"] or "unassessed"
        bands[str(band)] = bands.get(str(band), 0) + 1
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "location_kind": row["location_kind"],
        "location_ref": _location_ref(store, row),
        "location_label": row["location_label"],
        "surveyor": row["surveyor"],
        "commissioned_by": row["commissioned_by"],
        "commissioned_on": row["commissioned_on"],
        "started_on": row["started_on"],
        "reported_on": row["reported_on"],
        "report_ref": row["report_ref"],
        "closed_on": row["closed_on"],
        "closed_by": row["closed_by"],
        "cancel_reason": row["cancel_reason"],
        "status": row["status"],
        "materials": len(materials),
        "present_materials": len(present),
        "unassessed_materials": sum(1 for m in present if m["occupancy"] is None),
        "risk_bands": bands,
        "days_in_progress": (
            (on - _parse(row["started_on"])).days
            if row["status"] == "in_progress" and row["started_on"]
            else 0
        ),
        "notes": row["notes"],
    }
    if detail:
        view["material_list"] = [_material_view(store, item, on) for item in materials]
    return view


def commission_survey(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    location_kind: str,
    ref: Ref | None = None,
    label: str = "",
    surveyor: str,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Commission a survey of one location."""
    actor = require_actor(actor)
    require_choice(kind, SURVEY_KINDS, "survey kind")
    surveyor = require_text(surveyor, what="surveyor", max_len=120)
    on = on or date.today()
    with store.write():
        columns, snapshot = _resolve_location(store, location_kind, ref, label)
        code = next_code(store, "asbestos_surveys", "ASBS")
        survey_id = store.execute(
            "INSERT INTO asbestos_surveys (code, kind, location_kind,"
            " station_id, locomotive_id, vehicle_id, structure_id,"
            " location_label, surveyor, commissioned_by, commissioned_on,"
            " status, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'commissioned', ?, ?)",
            (
                code,
                kind,
                location_kind,
                columns["station_id"],
                columns["locomotive_id"],
                columns["vehicle_id"],
                columns["structure_id"],
                snapshot,
                surveyor,
                actor,
                on.isoformat(),
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "asbestos.survey.commission",
            "asbestos_surveys",
            survey_id,
            {"code": code, "kind": kind, "location_kind": location_kind},
        )
        return _survey_view(store, get_survey(store, survey_id), on)


def start_survey(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_survey(store, ref)
        check_transition(
            "asbestos survey", str(row["status"]), "in_progress", SURVEY_STATUSES
        )
        if on < _parse(row["commissioned_on"]):
            raise ValidationError("a survey cannot start before it was commissioned")
        store.execute(
            "UPDATE asbestos_surveys SET status = 'in_progress',"
            " started_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "asbestos.survey.start",
            "asbestos_surveys",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _survey_view(store, get_survey(store, int(row["id"])), on)


def report_survey(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    report_ref: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    report_ref = require_text(report_ref, what="report reference", max_len=120)
    on = on or date.today()
    with store.write():
        row = get_survey(store, ref)
        check_transition(
            "asbestos survey", str(row["status"]), "reported", SURVEY_STATUSES
        )
        if on < _parse(row["started_on"]):
            raise ValidationError("a survey cannot be reported before it started")
        store.execute(
            "UPDATE asbestos_surveys SET status = 'reported',"
            " reported_on = ?, report_ref = ? WHERE id = ?",
            (on.isoformat(), report_ref, row["id"]),
        )
        store.audit(
            actor,
            "asbestos.survey.report",
            "asbestos_surveys",
            int(row["id"]),
            {"code": row["code"], "report_ref": report_ref},
        )
        return _survey_view(store, get_survey(store, int(row["id"])), on)


def close_survey(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Close a reported survey; a second-person, gated act."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_survey(store, ref)
        check_transition(
            "asbestos survey", str(row["status"]), "closed", SURVEY_STATUSES
        )
        if on < _parse(row["reported_on"]):
            raise ValidationError("a survey cannot close before it was reported")
        if actor.casefold() in {
            str(row["surveyor"]).casefold(),
            str(row["commissioned_by"]).casefold(),
        }:
            raise ConflictError(
                "the surveyor or commissioner cannot close their own survey;"
                " a second person must close it"
            )
        present = [
            m for m in _materials_of(store, int(row["id"])) if m["status"] == "present"
        ]
        if row["kind"] in ("refurbishment", "demolition") and present:
            raise ConflictError(
                f"a {row['kind']} survey cannot close with"
                f" {len(present)} material(s) still present"
                f" ({', '.join(str(m['code']) for m in present)});"
                " remove or downgrade them first"
            )
        unassessed = [m for m in present if m["occupancy"] is None]
        if unassessed:
            raise ConflictError(
                "unassessed material(s) block closing:"
                f" {', '.join(str(m['code']) for m in unassessed)}"
            )
        uncovered = []
        for item in present:
            covered = store.one(
                "SELECT id FROM asbestos_actions WHERE material_id = ?"
                " AND status IN ('open', 'in_progress', 'done')",
                (item["id"],),
            )
            if covered is None:
                uncovered.append(str(item["code"]))
        if uncovered:
            raise ConflictError(
                "material(s) without a management action block closing:"
                f" {', '.join(uncovered)}"
            )
        store.execute(
            "UPDATE asbestos_surveys SET status = 'closed', closed_on = ?,"
            " closed_by = ? WHERE id = ?",
            (on.isoformat(), actor, row["id"]),
        )
        store.audit(
            actor,
            "asbestos.survey.close",
            "asbestos_surveys",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _survey_view(store, get_survey(store, int(row["id"])), on)


def cancel_survey(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_survey(store, ref)
        check_transition(
            "asbestos survey", str(row["status"]), "cancelled", SURVEY_STATUSES
        )
        store.execute(
            "UPDATE asbestos_surveys SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "asbestos.survey.cancel",
            "asbestos_surveys",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _survey_view(store, get_survey(store, int(row["id"])), on)


def list_surveys(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    location_kind: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(SURVEY_STATUSES), "survey status")
    if kind is not None:
        require_choice(kind, SURVEY_KINDS, "survey kind")
    if location_kind is not None:
        require_choice(location_kind, LOCATION_KINDS, "location kind")
    on = on or date.today()
    return [
        _survey_view(store, row, on)
        for row in store.all("SELECT * FROM asbestos_surveys ORDER BY code")
        if (status is None or row["status"] == status)
        and (kind is None or row["kind"] == kind)
        and (location_kind is None or row["location_kind"] == location_kind)
    ]


def show_survey(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _survey_view(store, get_survey(store, ref), on, detail=True)


def _priority_values(
    occupancy: int | None,
    activity: int | None,
    exposure: int | None,
    maintenance: int | None,
) -> tuple[int, int, int, int] | None:
    """All four priority factors or none; each 0-3."""
    values = (occupancy, activity, exposure, maintenance)
    if all(value is None for value in values):
        return None
    if any(value is None for value in values):
        raise ValidationError(
            "priority assessment needs all of occupancy, activity,"
            " exposure and maintenance (each 0-3), or none of them"
        )
    checked = tuple(
        require_int_range(int(value), what=name, low=0, high=3)
        for name, value in zip(PRIORITY_FACTORS, values, strict=True)
        if value is not None
    )
    return (checked[0], checked[1], checked[2], checked[3])


def add_material(
    store: Store,
    actor: str | None,
    survey_ref: Ref,
    *,
    product_kind: str,
    fibre_kind: str,
    identification: str = "presumed",
    location_detail: str,
    extent_hundredths: int,
    extent_unit: str,
    condition: str,
    surface_treatment: str,
    accessibility: str = "accessible",
    occupancy: int | None = None,
    activity: int | None = None,
    exposure: int | None = None,
    maintenance: int | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Record a material found by an in-progress survey."""
    actor = require_actor(actor)
    require_choice(product_kind, PRODUCT_KINDS, "product kind")
    require_choice(fibre_kind, FIBRE_KINDS, "fibre kind")
    require_choice(identification, IDENTIFICATIONS, "identification")
    require_choice(condition, CONDITIONS, "condition")
    require_choice(surface_treatment, SURFACE_TREATMENTS, "surface treatment")
    require_choice(accessibility, ACCESSIBILITIES, "accessibility")
    require_choice(extent_unit, EXTENT_UNITS, "extent unit")
    location_detail = require_text(location_detail, what="location detail", max_len=200)
    require_int_range(extent_hundredths, what="extent", low=1, high=100_000_000)
    if identification == "confirmed" and fibre_kind == "unknown_presumed":
        raise ValidationError(
            "a confirmed material must name its fibre; unknown fibre"
            " is presumed until sampled"
        )
    priority = _priority_values(occupancy, activity, exposure, maintenance)
    on = on or date.today()
    with store.write():
        survey = get_survey(store, survey_ref)
        if survey["status"] != "in_progress":
            raise TransitionError(
                f"materials are recorded while a survey is in progress;"
                f" {survey['code']} is {survey['status']}"
            )
        if on < _parse(survey["started_on"]):
            raise ValidationError("a material cannot predate its survey starting")
        code = next_code(store, "asbestos_materials", "ASBM")
        values: tuple[int | None, ...] = priority or (None, None, None, None)
        material_id = store.execute(
            "INSERT INTO asbestos_materials (code, survey_id, product_kind,"
            " fibre_kind, identification, location_detail,"
            " extent_hundredths, extent_unit, condition, surface_treatment,"
            " accessibility, occupancy, activity, exposure, maintenance,"
            " assessed_on, last_inspected_on, status, recorded_by, notes,"
            " created_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'present', ?, ?, ?, ?)",
            (
                code,
                survey["id"],
                product_kind,
                fibre_kind,
                identification,
                location_detail,
                extent_hundredths,
                extent_unit,
                condition,
                surface_treatment,
                accessibility,
                values[0],
                values[1],
                values[2],
                values[3],
                on.isoformat() if priority else None,
                on.isoformat(),
                actor,
                notes.strip()[:300],
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "asbestos.material.add",
            "asbestos_materials",
            material_id,
            {"code": code, "survey": survey["code"], "product_kind": product_kind},
        )
        return _material_view(store, get_material(store, material_id), on)


def assess_material(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    occupancy: int,
    activity: int,
    exposure: int,
    maintenance: int,
    on: date | None = None,
) -> dict[str, Any]:
    """Record (or revise) the priority assessment of a material."""
    actor = require_actor(actor)
    checked = _priority_values(occupancy, activity, exposure, maintenance)
    priority = checked if checked is not None else (0, 0, 0, 0)
    on = on or date.today()
    with store.write():
        row = get_material(store, ref)
        if row["status"] != "present":
            raise TransitionError(
                f"{row['code']} is {row['status']} and cannot be assessed"
            )
        if on < _parse(row["created_on"]):
            raise ValidationError("an assessment cannot predate the material")
        store.execute(
            "UPDATE asbestos_materials SET occupancy = ?, activity = ?,"
            " exposure = ?, maintenance = ?, assessed_on = ? WHERE id = ?",
            (*priority, on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "asbestos.material.assess",
            "asbestos_materials",
            int(row["id"]),
            {"code": row["code"], "priority_score": priority_score(*priority)},
        )
        return _material_view(store, get_material(store, int(row["id"])), on)


def list_materials(
    store: Store,
    *,
    status: str | None = None,
    risk_band_filter: str | None = None,
    identification: str | None = None,
    location_kind: str | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ("present", "removed", "not_asbestos"), "status")
    if risk_band_filter is not None:
        require_choice(risk_band_filter, (*RISK_BANDS, "unassessed"), "risk band")
    if identification is not None:
        require_choice(identification, IDENTIFICATIONS, "identification")
    if location_kind is not None:
        require_choice(location_kind, LOCATION_KINDS, "location kind")
    on = on or date.today()
    views = [
        _material_view(store, row, on)
        for row in store.all("SELECT * FROM asbestos_materials ORDER BY code")
    ]
    return [
        view
        for view in views
        if (status is None or view["status"] == status)
        and (
            risk_band_filter is None
            or (view["risk_band"] or "unassessed") == risk_band_filter
        )
        and (identification is None or view["identification"] == identification)
        and (location_kind is None or view["location_kind"] == location_kind)
        and (not overdue_only or view["reinspection_overdue"])
    ]


def show_material(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _material_view(store, get_material(store, ref), on, detail=True)


def _sample_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "material_id": row["material_id"],
        "sampled_on": row["sampled_on"],
        "sampler": row["sampler"],
        "lab_ref": row["lab_ref"],
        "result": row["result"],
        "notes": row["notes"],
    }


def record_sample(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    sampler: str,
    lab_ref: str,
    result: str,
    sampled_on: date | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Record a laboratory sample result against a material.

    A fibre result confirms the material and names its fibre.  A
    ``none_detected`` result changes nothing by itself: downgrading
    is a separate second-person act citing the sample.
    """
    actor = require_actor(actor)
    sampler = require_text(sampler, what="sampler", max_len=120)
    lab_ref = require_text(lab_ref, what="lab reference", max_len=120)
    require_choice(result, SAMPLE_RESULTS, "sample result")
    on = on or date.today()
    sampled_on = sampled_on or on
    if sampled_on > on:
        raise ValidationError("a sample cannot be dated in the future")
    with store.write():
        row = get_material(store, ref)
        if row["status"] != "present":
            raise TransitionError(
                f"{row['code']} is {row['status']} and cannot be sampled"
            )
        if sampled_on < _parse(row["created_on"]):
            raise ValidationError("a sample cannot predate the material")
        clash = store.one(
            "SELECT code FROM asbestos_samples WHERE material_id = ?"
            " AND lab_ref = ?",
            (row["id"], lab_ref),
        )
        if clash:
            raise ConflictError(
                f"sample {lab_ref} is already recorded as {clash['code']}"
            )
        code = next_code(store, "asbestos_samples", "ASBP")
        sample_id = store.execute(
            "INSERT INTO asbestos_samples (code, material_id, sampled_on,"
            " sampler, lab_ref, result, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                sampled_on.isoformat(),
                sampler,
                lab_ref,
                result,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        if result != "none_detected":
            store.execute(
                "UPDATE asbestos_materials SET identification = 'confirmed',"
                " fibre_kind = ? WHERE id = ?",
                (result, row["id"]),
            )
        store.audit(
            actor,
            "asbestos.material.sample",
            "asbestos_materials",
            int(row["id"]),
            {"code": row["code"], "sample": code, "result": result},
        )
        view = _sample_view(
            store.one("SELECT * FROM asbestos_samples WHERE id = ?", (sample_id,)) or {}
        )
        view["material"] = row["code"]
        updated = get_material(store, int(row["id"]))
        view["identification"] = updated["identification"]
        view["fibre_kind"] = updated["fibre_kind"]
        return view


def downgrade_material(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    sample_ref: str,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Mark a material not-asbestos on a none-detected sample.

    Second-person rule: the actor may be neither the sampler of the
    cited sample nor whoever recorded the material, and the cited
    reference must be the latest sample, with no fibre detected.
    Open management actions are cancelled with the downgrade.
    """
    actor = require_actor(actor)
    sample_ref = require_text(sample_ref, what="sample reference", max_len=120)
    reason = require_text(reason, what="downgrade reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_material(store, ref)
        if row["status"] != "present":
            raise TransitionError(f"{row['code']} is already {row['status']}")
        latest = store.one(
            "SELECT * FROM asbestos_samples WHERE material_id = ?"
            " ORDER BY sampled_on DESC, id DESC",
            (row["id"],),
        )
        if latest is None or str(latest["lab_ref"]) != sample_ref:
            raise ConflictError(
                f"{sample_ref} is not the latest sample for {row['code']};"
                " a downgrade must cite the most recent result"
            )
        if latest["result"] != "none_detected":
            raise ConflictError(
                f"sample {sample_ref} detected {latest['result']};"
                f" {row['code']} cannot be downgraded"
            )
        if actor.casefold() in {
            str(latest["sampler"]).casefold(),
            str(row["recorded_by"]).casefold(),
        }:
            raise ConflictError(
                "the sampler or recorder cannot downgrade their own"
                " material; a second person must do it"
            )
        store.execute(
            "UPDATE asbestos_materials SET status = 'not_asbestos',"
            " downgraded_on = ?, downgrade_sample_ref = ? WHERE id = ?",
            (on.isoformat(), sample_ref, row["id"]),
        )
        store.execute(
            "UPDATE asbestos_actions SET status = 'cancelled',"
            " cancel_reason = 'material downgraded to not-asbestos'"
            " WHERE material_id = ? AND status IN ('open', 'in_progress')",
            (row["id"],),
        )
        store.audit(
            actor,
            "asbestos.material.downgrade",
            "asbestos_materials",
            int(row["id"]),
            {"code": row["code"], "sample_ref": sample_ref, "reason": reason},
        )
        return _material_view(store, get_material(store, int(row["id"])), on)


def _action_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    open_ended = row["status"] in ("open", "in_progress")
    due = _parse(row["due_on"])
    return {
        "id": row["id"],
        "code": row["code"],
        "material_id": row["material_id"],
        "kind": row["kind"],
        "owner": row["owner"],
        "due_on": row["due_on"],
        "status": row["status"],
        "overdue": bool(open_ended and due < on),
        "days_overdue": (on - due).days if open_ended and due < on else 0,
        "started_on": row["started_on"],
        "completed_on": row["completed_on"],
        "completed_by": row["completed_by"],
        "cancel_reason": row["cancel_reason"],
        "completion_notes": row["completion_notes"],
    }


def _action_view_full(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    view = _action_view(row, on)
    material = get_material(store, int(row["material_id"]))
    view["material"] = material["code"]
    view["risk_band"] = _scores(material)["risk_band"]
    return view


def add_action(
    store: Store,
    actor: str | None,
    material_ref: Ref,
    *,
    kind: str,
    owner: str,
    due_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(kind, ACTION_KINDS, "action kind")
    owner = require_text(owner, what="action owner", max_len=120)
    on = on or date.today()
    if due_on < on:
        raise ValidationError("an action cannot be created already overdue")
    with store.write():
        material = get_material(store, material_ref)
        if material["status"] != "present":
            raise TransitionError(
                f"{material['code']} is {material['status']};"
                " it needs no management action"
            )
        clash = store.one(
            "SELECT code FROM asbestos_actions WHERE material_id = ?"
            " AND kind = ? AND status IN ('open', 'in_progress')",
            (material["id"], kind),
        )
        if clash:
            raise ConflictError(
                f"{material['code']} already has an open {kind} action"
                f" ({clash['code']})"
            )
        code = next_code(store, "asbestos_actions", "ASBA")
        action_id = store.execute(
            "INSERT INTO asbestos_actions (code, material_id, kind, owner,"
            " due_on, status, created_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                code,
                material["id"],
                kind,
                owner,
                due_on.isoformat(),
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "asbestos.action.add",
            "asbestos_actions",
            action_id,
            {"code": code, "material": material["code"], "kind": kind},
        )
        return _action_view_full(store, get_action(store, action_id), on)


def start_action(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_action(store, ref)
        check_transition(
            "asbestos action", str(row["status"]), "in_progress", ACTION_STATUSES
        )
        store.execute(
            "UPDATE asbestos_actions SET status = 'in_progress',"
            " started_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "asbestos.action.start",
            "asbestos_actions",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _action_view_full(store, get_action(store, int(row["id"])), on)


def complete_action(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Complete an action, applying its effect to the material.

    Encapsulation seals the surface and enclosure makes the material
    inaccessible (both re-derive the score and restart the
    reinspection clock).  A remove action completes only through a
    removal job with clearance, never by hand.
    """
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_action(store, ref)
        check_transition("asbestos action", str(row["status"]), "done", ACTION_STATUSES)
        if row["kind"] == "remove":
            raise ConflictError(
                "a remove action completes through a removal job with"
                " clearance, not by hand"
            )
        if on < _parse(row["created_on"]):
            raise ValidationError("an action cannot complete before it was created")
        material = get_material(store, int(row["material_id"]))
        if row["kind"] == "encapsulate":
            store.execute(
                "UPDATE asbestos_materials SET surface_treatment = 'sealed',"
                " last_inspected_on = ? WHERE id = ?",
                (on.isoformat(), material["id"]),
            )
        elif row["kind"] == "enclose":
            store.execute(
                "UPDATE asbestos_materials SET accessibility = 'inaccessible',"
                " last_inspected_on = ? WHERE id = ?",
                (on.isoformat(), material["id"]),
            )
        store.execute(
            "UPDATE asbestos_actions SET status = 'done', completed_on = ?,"
            " completed_by = ?, completion_notes = ? WHERE id = ?",
            (on.isoformat(), actor, notes.strip()[:300], row["id"]),
        )
        store.audit(
            actor,
            "asbestos.action.complete",
            "asbestos_actions",
            int(row["id"]),
            {"code": row["code"], "kind": row["kind"]},
        )
        return _action_view_full(store, get_action(store, int(row["id"])), on)


def cancel_action(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_action(store, ref)
        check_transition(
            "asbestos action", str(row["status"]), "cancelled", ACTION_STATUSES
        )
        store.execute(
            "UPDATE asbestos_actions SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "asbestos.action.cancel",
            "asbestos_actions",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _action_view_full(store, get_action(store, int(row["id"])), on)


def list_actions(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    material_ref: Ref | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(ACTION_STATUSES), "action status")
    if kind is not None:
        require_choice(kind, ACTION_KINDS, "action kind")
    on = on or date.today()
    material_id = (
        int(get_material(store, material_ref)["id"])
        if material_ref is not None
        else None
    )
    views = [
        _action_view_full(store, row, on)
        for row in store.all("SELECT * FROM asbestos_actions ORDER BY due_on, code")
    ]
    return [
        view
        for view in views
        if (status is None or view["status"] == status)
        and (kind is None or view["kind"] == kind)
        and (material_id is None or view["material_id"] == material_id)
        and (not overdue_only or view["overdue"])
    ]


def _reinspection_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "material_id": row["material_id"],
        "inspected_on": row["inspected_on"],
        "inspector": row["inspector"],
        "previous_condition": row["previous_condition"],
        "condition": row["condition"],
        "condition_changed": row["condition"] != row["previous_condition"],
        "surface_treatment": row["surface_treatment"],
        "accessibility": row["accessibility"],
        "occupancy": row["occupancy"],
        "activity": row["activity"],
        "exposure": row["exposure"],
        "maintenance": row["maintenance"],
        "notes": row["notes"],
    }


def reinspect_material(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    inspector: str,
    condition: str,
    surface_treatment: str,
    accessibility: str | None = None,
    occupancy: int | None = None,
    activity: int | None = None,
    exposure: int | None = None,
    maintenance: int | None = None,
    inspected_on: date | None = None,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Reinspect a present material, keeping history.

    Condition and surface are re-recorded, priority factors may be
    revised with them, and the score, band and next due date are
    re-derived from the new state.  The view reports the score
    movement so deterioration is visible at a glance.
    """
    actor = require_actor(actor)
    inspector = require_text(inspector, what="inspector", max_len=120)
    require_choice(condition, CONDITIONS, "condition")
    require_choice(surface_treatment, SURFACE_TREATMENTS, "surface treatment")
    if accessibility is not None:
        require_choice(accessibility, ACCESSIBILITIES, "accessibility")
    priority = _priority_values(occupancy, activity, exposure, maintenance)
    on = on or date.today()
    inspected_on = inspected_on or on
    if inspected_on > on:
        raise ValidationError("a reinspection cannot be dated in the future")
    with store.write():
        row = get_material(store, ref)
        if row["status"] != "present":
            raise TransitionError(
                f"{row['code']} is {row['status']} and needs no reinspection"
            )
        if inspected_on < _parse(row["last_inspected_on"]):
            raise ValidationError(
                "a reinspection cannot predate the last inspection"
                f" ({row['last_inspected_on']})"
            )
        before = _scores(row)
        code = next_code(store, "asbestos_reinspections", "ASBR")
        values: tuple[int | None, ...] = priority or (
            row["occupancy"],
            row["activity"],
            row["exposure"],
            row["maintenance"],
        )
        reinspection_id = store.execute(
            "INSERT INTO asbestos_reinspections (code, material_id,"
            " inspected_on, inspector, previous_condition, condition,"
            " surface_treatment, accessibility, occupancy, activity,"
            " exposure, maintenance, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                inspected_on.isoformat(),
                inspector,
                row["condition"],
                condition,
                surface_treatment,
                accessibility or row["accessibility"],
                values[0],
                values[1],
                values[2],
                values[3],
                notes.strip()[:300],
                now_iso(),
            ),
        )
        if priority:
            store.execute(
                "UPDATE asbestos_materials SET condition = ?,"
                " surface_treatment = ?, accessibility = ?,"
                " occupancy = ?, activity = ?, exposure = ?,"
                " maintenance = ?, assessed_on = ?,"
                " last_inspected_on = ? WHERE id = ?",
                (
                    condition,
                    surface_treatment,
                    accessibility or row["accessibility"],
                    *priority,
                    inspected_on.isoformat(),
                    inspected_on.isoformat(),
                    row["id"],
                ),
            )
        else:
            store.execute(
                "UPDATE asbestos_materials SET condition = ?,"
                " surface_treatment = ?, accessibility = ?,"
                " last_inspected_on = ? WHERE id = ?",
                (
                    condition,
                    surface_treatment,
                    accessibility or row["accessibility"],
                    inspected_on.isoformat(),
                    row["id"],
                ),
            )
        store.audit(
            actor,
            "asbestos.material.reinspect",
            "asbestos_materials",
            int(row["id"]),
            {"code": row["code"], "reinspection": code, "condition": condition},
        )
        updated = get_material(store, int(row["id"]))
        view = _reinspection_view(
            store.one(
                "SELECT * FROM asbestos_reinspections WHERE id = ?",
                (reinspection_id,),
            )
            or {}
        )
        view["material"] = row["code"]
        view["previous_material_score"] = before["material_score"]
        view["previous_risk_band"] = before["risk_band"]
        material_view = _material_view(store, updated, on)
        view["material_score"] = material_view["material_score"]
        view["risk_band"] = material_view["risk_band"]
        view["next_reinspection_due"] = material_view["next_reinspection_due"]
        return view


def _removal_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    material = get_material(store, int(row["material_id"]))
    scores = _scores(material)
    notified = _parse(row["notified_on"]) if row["notified_on"] else None
    planned = _parse(row["planned_start_on"])
    return {
        "id": row["id"],
        "code": row["code"],
        "material": material["code"],
        "material_id": row["material_id"],
        "product_kind": material["product_kind"],
        "licensable": scores["licensable"],
        "contractor": row["contractor"],
        "licensed": bool(row["licensed"]),
        "licence_ref": row["licence_ref"],
        "notified_on": row["notified_on"],
        "planned_start_on": row["planned_start_on"],
        "notification_lead_days": (planned - notified).days if notified else None,
        "started_on": row["started_on"],
        "completed_on": row["completed_on"],
        "status": row["status"],
        "enclosure": bool(row["enclosure"]),
        "clearance_cert_ref": row["clearance_cert_ref"],
        "air_test_result": row["air_test_result"],
        "waste_consignment_ref": row["waste_consignment_ref"],
        "cost_cents": row["cost_cents"],
        "cost": format_money(int(row["cost_cents"])),
        "cancel_reason": row["cancel_reason"],
        "start_overdue": bool(row["status"] == "planned" and planned < on),
        "notes": row["notes"],
    }


def plan_removal(
    store: Store,
    actor: str | None,
    material_ref: Ref,
    *,
    contractor: str,
    licensed: bool = False,
    licence_ref: str = "",
    notified_on: date | None = None,
    planned_start_on: date,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Plan a removal job, enforcing the licensed-work rules."""
    actor = require_actor(actor)
    contractor = require_text(contractor, what="contractor", max_len=160)
    licence_ref = licence_ref.strip()
    if licensed and not licence_ref:
        raise ValidationError("a licensed contractor needs a licence reference")
    on = on or date.today()
    if planned_start_on < on:
        raise ValidationError("a removal cannot be planned to start in the past")
    if notified_on is not None and notified_on > planned_start_on:
        raise ValidationError("notification cannot follow the planned start")
    with store.write():
        material = get_material(store, material_ref)
        if material["status"] != "present":
            raise TransitionError(
                f"{material['code']} is {material['status']};"
                " there is nothing to remove"
            )
        clash = store.one(
            "SELECT code FROM asbestos_removals WHERE material_id = ?"
            " AND status IN ('planned', 'in_progress')",
            (material["id"],),
        )
        if clash:
            raise ConflictError(
                f"{material['code']} already has removal {clash['code']}"
                " planned or under way"
            )
        if _scores(material)["licensable"]:
            if not licensed:
                raise ConflictError(
                    f"{material['code']} is licensable work"
                    f" ({material['product_kind']}); it needs a licensed"
                    " contractor"
                )
            if notified_on is None:
                raise ConflictError(
                    "licensable removal must be notified before it is planned"
                )
            lead = (planned_start_on - notified_on).days
            if lead < NOTIFICATION_LEAD_DAYS:
                raise ConflictError(
                    f"licensable removal needs {NOTIFICATION_LEAD_DAYS} days'"
                    f" notification; {notified_on} to {planned_start_on}"
                    f" gives {lead}"
                )
        code = next_code(store, "asbestos_removals", "ASBX")
        removal_id = store.execute(
            "INSERT INTO asbestos_removals (code, material_id, contractor,"
            " licensed, licence_ref, notified_on, planned_start_on, status,"
            " notes, created_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?, ?)",
            (
                code,
                material["id"],
                contractor,
                int(licensed),
                licence_ref[:120],
                notified_on.isoformat() if notified_on else None,
                planned_start_on.isoformat(),
                notes.strip()[:300],
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "asbestos.removal.plan",
            "asbestos_removals",
            removal_id,
            {"code": code, "material": material["code"], "licensed": licensed},
        )
        return _removal_view(store, get_removal(store, removal_id), on)


def start_removal(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    enclosure: bool = False,
    on: date | None = None,
) -> dict[str, Any]:
    """Start a planned removal; licensable work needs its enclosure."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_removal(store, ref)
        check_transition(
            "asbestos removal", str(row["status"]), "in_progress", REMOVAL_STATUSES
        )
        material = get_material(store, int(row["material_id"]))
        if material["status"] != "present":
            raise TransitionError(
                f"{material['code']} is {material['status']};"
                " the removal cannot start"
            )
        if _scores(material)["licensable"]:
            if not enclosure:
                raise ConflictError(
                    "licensable removal starts inside an enclosure;"
                    " confirm it with --enclosure"
                )
            notified = _parse(row["notified_on"])
            if on < notified + timedelta(days=NOTIFICATION_LEAD_DAYS):
                raise ConflictError(
                    f"the {NOTIFICATION_LEAD_DAYS}-day notification period"
                    f" runs to {notified + timedelta(days=NOTIFICATION_LEAD_DAYS)};"
                    " the removal cannot start yet"
                )
        if on < _parse(row["created_on"]):
            raise ValidationError("a removal cannot start before it was planned")
        store.execute(
            "UPDATE asbestos_removals SET status = 'in_progress',"
            " started_on = ?, enclosure = ? WHERE id = ?",
            (on.isoformat(), int(enclosure), row["id"]),
        )
        store.audit(
            actor,
            "asbestos.removal.start",
            "asbestos_removals",
            int(row["id"]),
            {"code": row["code"], "enclosure": enclosure},
        )
        return _removal_view(store, get_removal(store, int(row["id"])), on)


def complete_removal(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    clearance_cert_ref: str,
    air_test_result: str,
    waste_consignment_ref: str,
    cost_cents: int,
    on: date | None = None,
) -> dict[str, Any]:
    """Complete a removal on clearance, marking the material removed.

    The clearance certificate, a passed air test and the waste
    consignment reference are all required; a failed air test is a
    negative answer and the enclosure stays up.  Open remove
    actions complete with the job, other open actions are
    cancelled as moot.
    """
    actor = require_actor(actor)
    clearance_cert_ref = require_text(
        clearance_cert_ref, what="clearance certificate reference", max_len=120
    )
    waste_consignment_ref = require_text(
        waste_consignment_ref, what="waste consignment reference", max_len=120
    )
    require_choice(air_test_result, ("pass", "fail"), "air test result")
    require_int_range(cost_cents, what="cost", low=0, high=1_000_000_000)
    on = on or date.today()
    with store.write():
        row = get_removal(store, ref)
        check_transition(
            "asbestos removal", str(row["status"]), "completed", REMOVAL_STATUSES
        )
        if air_test_result != "pass":
            raise ConflictError(
                "the air test failed; the enclosure stays up and the"
                " material is not cleared as removed"
            )
        if on < _parse(row["started_on"]):
            raise ValidationError("a removal cannot complete before it started")
        store.execute(
            "UPDATE asbestos_removals SET status = 'completed',"
            " completed_on = ?, clearance_cert_ref = ?,"
            " air_test_result = ?, waste_consignment_ref = ?,"
            " cost_cents = ? WHERE id = ?",
            (
                on.isoformat(),
                clearance_cert_ref,
                air_test_result,
                waste_consignment_ref,
                cost_cents,
                row["id"],
            ),
        )
        store.execute(
            "UPDATE asbestos_materials SET status = 'removed',"
            " removed_on = ? WHERE id = ?",
            (on.isoformat(), row["material_id"]),
        )
        store.execute(
            "UPDATE asbestos_actions SET status = 'done', completed_on = ?,"
            " completed_by = ?, completion_notes = 'completed by removal job'"
            " WHERE material_id = ? AND kind = 'remove'"
            " AND status IN ('open', 'in_progress')",
            (on.isoformat(), actor, row["material_id"]),
        )
        store.execute(
            "UPDATE asbestos_actions SET status = 'cancelled',"
            " cancel_reason = 'material removed'"
            " WHERE material_id = ? AND kind <> 'remove'"
            " AND status IN ('open', 'in_progress')",
            (row["material_id"],),
        )
        store.audit(
            actor,
            "asbestos.removal.complete",
            "asbestos_removals",
            int(row["id"]),
            {"code": row["code"], "cost_cents": cost_cents},
        )
        return _removal_view(store, get_removal(store, int(row["id"])), on)


def cancel_removal(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_removal(store, ref)
        check_transition(
            "asbestos removal", str(row["status"]), "cancelled", REMOVAL_STATUSES
        )
        store.execute(
            "UPDATE asbestos_removals SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "asbestos.removal.cancel",
            "asbestos_removals",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _removal_view(store, get_removal(store, int(row["id"])), on)


def list_removals(
    store: Store,
    *,
    status: str | None = None,
    material_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(REMOVAL_STATUSES), "removal status")
    on = on or date.today()
    material_id = (
        int(get_material(store, material_ref)["id"])
        if material_ref is not None
        else None
    )
    return [
        _removal_view(store, row, on)
        for row in store.all(
            "SELECT * FROM asbestos_removals ORDER BY planned_start_on, code"
        )
        if (status is None or row["status"] == status)
        and (material_id is None or row["material_id"] == material_id)
    ]


def show_removal(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    return _removal_view(store, get_removal(store, ref), on)


def permit_check(
    store: Store,
    *,
    location_kind: str,
    ref: Ref | None = None,
    label: str = "",
    intrusive: bool = True,
    on: date | None = None,
) -> dict[str, Any]:
    """Whether work may proceed at a location, and why not.

    Intrusive work is blocked by no reported survey on record,
    unassessed presumed materials, overdue actions on high or
    very-high risk materials, a restriction of access in force, or
    a removal enclosure currently up.  Non-intrusive work is only
    blocked by the enclosure.  Everything else asbestos-shaped is
    reported as a warning so the permit issuer sees it.
    """
    on = on or date.today()
    columns, snapshot = _resolve_location(store, location_kind, ref, label)
    surveys = _surveys_at(store, location_kind, columns, snapshot)
    materials: list[dict[str, Any]] = []
    for survey in surveys:
        materials.extend(_materials_of(store, int(survey["id"])))
    present = [m for m in materials if m["status"] == "present"]
    blockers: list[str] = []
    warnings: list[str] = []
    reported = [s for s in surveys if s["status"] in ("reported", "closed")]
    if intrusive and not reported:
        blockers.append(
            f"no reported asbestos survey on record for {snapshot};"
            " survey before intrusive work"
        )
    highest: str | None = None
    for item in present:
        scores = _scores(item)
        band = scores["risk_band"]
        if band and (
            highest is None or RISK_BANDS.index(str(band)) > RISK_BANDS.index(highest)
        ):
            highest = str(band)
        due = _next_due(item, scores)
        if (
            intrusive
            and not scores["assessed"]
            and item["identification"] == "presumed"
        ):
            blockers.append(
                f"{item['code']} is presumed asbestos and unassessed"
                f" ({item['location_detail']})"
            )
        elif not scores["assessed"]:
            warnings.append(f"{item['code']} has no priority assessment yet")
        if due and due < on:
            warnings.append(
                f"{item['code']} reinspection is overdue since {due.isoformat()}"
            )
        for action in store.all(
            "SELECT * FROM asbestos_actions WHERE material_id = ?"
            " ORDER BY due_on, id",
            (item["id"],),
        ):
            view = _action_view(action, on)
            if (
                intrusive
                and action["kind"] == "restrict_access"
                and action["status"] == "done"
            ):
                blockers.append(
                    f"access is restricted at {item['code']}"
                    f" ({item['location_detail']})"
                )
            if view["overdue"]:
                message = (
                    f"action {action['code']} ({action['kind']}) on"
                    f" {item['code']} is {view['days_overdue']} day(s) overdue"
                )
                if intrusive and band in ("high", "very_high"):
                    blockers.append(message)
                else:
                    warnings.append(message)
        for removal in store.all(
            "SELECT * FROM asbestos_removals WHERE material_id = ?"
            " AND status = 'in_progress'",
            (item["id"],),
        ):
            blockers.append(
                f"removal {removal['code']} is under way on {item['code']};"
                " the enclosure is up"
            )
    if present and not blockers:
        warnings.append(
            f"{len(present)} asbestos material(s) present at {snapshot};"
            " brief the gang and do not disturb them"
        )
    return {
        "location_kind": location_kind,
        "location_ref": (_location_ref(store, surveys[0]) if surveys else None),
        "location_label": snapshot,
        "intrusive": intrusive,
        "allowed": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "surveys": len(surveys),
        "reported_surveys": len(reported),
        "present_materials": len(present),
        "highest_risk_band": highest,
        "checked_on": on.isoformat(),
    }


def due_list(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    """Overdue and upcoming reinspections, actions and removals."""
    require_int_range(within_days, what="within_days", low=0, high=3650)
    on = on or date.today()
    horizon = on + timedelta(days=within_days)
    reinspections = []
    unassessed = []
    for row in store.all(
        "SELECT * FROM asbestos_materials WHERE status = 'present'" " ORDER BY code"
    ):
        view = _material_view(store, row, on)
        due = view["next_reinspection_due"]
        if due and _parse(due) <= horizon:
            reinspections.append(view)
        if (
            not view["assessed"]
            and (on - _parse(row["created_on"])).days > UNASSESSED_CHASE_DAYS
        ):
            unassessed.append(view)
    actions = [
        view
        for view in list_actions(store, on=on)
        if view["status"] in ("open", "in_progress")
        and _parse(view["due_on"]) <= horizon
    ]
    removals = [
        view
        for view in list_removals(store, status="planned", on=on)
        if _parse(view["planned_start_on"]) <= horizon
    ]
    stale = [
        view
        for view in list_surveys(store, status="in_progress", on=on)
        if int(view["days_in_progress"]) > STALE_SURVEY_DAYS
    ]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "reinspections_due": reinspections,
        "actions_due": actions,
        "removals_planned": removals,
        "unassessed_materials": unassessed,
        "stale_surveys": stale,
        "overdue_reinspections": sum(
            1 for view in reinspections if view["reinspection_overdue"]
        ),
        "overdue_actions": sum(1 for view in actions if view["overdue"]),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Register totals by band, location, identification and spend."""
    on = on or date.today()
    surveys = store.all("SELECT * FROM asbestos_surveys")
    materials = store.all("SELECT * FROM asbestos_materials")
    present = [m for m in materials if m["status"] == "present"]
    bands: dict[str, int] = {band: 0 for band in (*RISK_BANDS, "unassessed")}
    by_location: dict[str, int] = {}
    presumed = confirmed = licensable = 0
    overdue_reinspections = 0
    for item in present:
        scores = _scores(item)
        bands[str(scores["risk_band"] or "unassessed")] += 1
        survey = get_survey(store, int(item["survey_id"]))
        kind = str(survey["location_kind"])
        by_location[kind] = by_location.get(kind, 0) + 1
        if item["identification"] == "presumed":
            presumed += 1
        else:
            confirmed += 1
        if scores["licensable"]:
            licensable += 1
        due = _next_due(item, scores)
        if due and due < on:
            overdue_reinspections += 1
    actions = list_actions(store, on=on)
    removals = list_removals(store, on=on)
    spend = sum(
        int(view["cost_cents"]) for view in removals if view["status"] == "completed"
    )
    return {
        "on": on.isoformat(),
        "surveys": len(surveys),
        "surveys_by_status": {
            status: sum(1 for s in surveys if s["status"] == status)
            for status in SURVEY_STATUSES
        },
        "materials_present": len(present),
        "materials_removed": sum(1 for m in materials if m["status"] == "removed"),
        "materials_not_asbestos": sum(
            1 for m in materials if m["status"] == "not_asbestos"
        ),
        "risk_bands": bands,
        "present_by_location_kind": by_location,
        "presumed": presumed,
        "confirmed": confirmed,
        "licensable_present": licensable,
        "overdue_reinspections": overdue_reinspections,
        "open_actions": sum(
            1 for a in actions if a["status"] in ("open", "in_progress")
        ),
        "overdue_actions": sum(1 for a in actions if a["overdue"]),
        "removals_by_status": {
            status: sum(1 for r in removals if r["status"] == status)
            for status in REMOVAL_STATUSES
        },
        "removal_spend_cents": spend,
        "removal_spend": format_money(spend),
    }
