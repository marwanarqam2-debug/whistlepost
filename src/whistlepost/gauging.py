"""Loading-gauge and structure-gauge clearance management.

Whether a vehicle fits the railway is derived, never asserted.
Three measured things meet here: a gauging *profile* (one
locomotive's or vehicle's envelope -- half-width points at heights
above rail, plus sway and bounce allowances), a *clearance* (one
lineside obstruction surveyed as clearance-from-centreline points
at heights, with a soffit height where there is something overhead),
and an *assessment* that sets an approved profile against every
current clearance on a section and at its end stations.  The
margin at a clearance point is the surveyed clearance less the
profile's dynamic half-width at that height (interpolated between
measured points, rounded up -- gauging arithmetic is conservative
or it is nothing), and the vertical margin is the soffit less the
profile's top and bounce.  The worst margin wins, per clearance
and overall: at least ``CLEAR_MARGIN_MM`` is clear at line speed,
a positive but thinner margin is restricted under a derived speed
cap, a negative margin is foul and the asset is prohibited over
that section, and a section nobody has surveyed is honestly
``unknown`` rather than silently clear.

Profiles are measured by one person and approved by a structures
examiner who is not the measurer; approving a new profile
supersedes the asset's old one and stales every assessment made
from it.  Clearances carry a re-survey due date; track work pulls
that date in and stales the section's assessments, because
tamping and slewing move the railway under the structures.  An
overdue clearance still counts in an assessment but caps the
verdict at restricted -- stale measurements do not earn full
speed.  A gauging run is the physical proof: an asset carrying a
frame of stated size over a section, led by a driver.  Findings
record what the frame found; contact, or any negative margin, is
foul whatever severity the recorder claims -- it raises a safety
defect in ``maintenance`` against the run's asset, invalidates
the clearance it struck, stales the section's assessments and
blocks completing the run as a clean proof (it may still be
aborted, or completed once the finding is resolved, which needs
its defect resolved first).

Manual restrictions sit beside the derived verdicts in one
register.  ``clearance_for`` is the question other work asks --
is this asset cleared over this section, at what maximum speed,
and why not if not -- answering from the active profile, the
current assessment, manual restrictions, the section's own limit
and the asset's maximum, worst fact wins.  ``require_cleared``
raises ``FitnessError`` on a negative answer.  All dimensions are
integer millimetres, speeds integer km/h, money integer cents;
moments are naive local datetimes stored as ISO text to the
minute.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from . import identifiers
from .crew import get_person, require_competency
from .errors import ConflictError, FitnessError, ValidationError
from .line import get_section, get_station, sections_between
from .maintenance import get_defect, report_defect
from .mutations import check_transition, require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, get_record, next_code, now_iso, parse_stored_date
from .structures import get_structure
from .values import (
    add_months,
    format_money,
    require_choice,
    require_int_range,
    require_text,
)

PROFILE_STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("active", "withdrawn"),
    "active": ("superseded", "withdrawn"),
    "superseded": (),
    "withdrawn": (),
}
CLEARANCE_KINDS = (
    "platform",
    "bridge",
    "tunnel",
    "footbridge",
    "signal",
    "lineside",
    "other",
)
# Kinds with something overhead: a soffit height is part of the survey.
SOFFIT_KINDS = ("tunnel", "bridge", "footbridge")
SIDES = ("left", "right", "both")
CLEARANCE_STATUSES = ("current", "superseded", "invalidated")
VERDICTS = ("clear", "restricted", "foul", "unknown")
_VERDICT_RANK = {"clear": 0, "restricted": 1, "unknown": 2, "foul": 3}
ASSESSMENT_STATUSES = ("current", "superseded", "stale")
RUN_STATUSES: dict[str, tuple[str, ...]] = {
    "planned": ("running", "cancelled"),
    "running": ("completed", "aborted"),
    "completed": (),
    "aborted": (),
    "cancelled": (),
}
RUN_LIVE = ("planned", "running")
FINDING_KINDS = ("contact", "near_miss", "vegetation", "debris", "other")
SEVERITIES = ("minor", "major", "critical")
_SEVERITY_RANK = {"minor": 0, "major": 1, "critical": 2}
RESTRICTION_KINDS = ("speed", "prohibition")
TRACK_WORK_KINDS = ("tamping", "relaying", "slewing", "ballasting", "other")
COST_KINDS = ("labour", "equipment", "other")
# Margin bands, worst margin wins.  At or above CLEAR the asset
# runs at line speed; below it the cap steps down as the margin
# thins, and below zero the asset does not run at all.
CLEAR_MARGIN_MM = 150
# (minimum margin mm, speed cap km/h), tightest band last.
MARGIN_SPEED_CAPS = ((75, 25), (25, 10), (0, 5))
STALE_CLEARANCE_CAP_KMH = 25  # overdue survey: restricted at best
RESURVEY_MONTHS = 60  # default clearance survey life
TRACK_WORK_RESURVEY_DAYS = 14  # re-survey owed after track work
SURVEY_WARN_DAYS = 90  # re-survey due-soon horizon
MIN_PROFILE_POINTS = 3
MIN_CLEARANCE_POINTS = 2
# A profile must be measured low, through the body and over the
# roof curve, or interpolation is guesswork where it matters.
PROFILE_LOWEST_POINT_MAX_MM = 1000
PROFILE_HIGHEST_POINT_MIN_MM = 2500
MAX_RUN_SPEED_KMH = 60  # a gauging frame is not run at line speed


def parse_moment(text: str) -> datetime:
    """Parse 'YYYY-MM-DDTHH:MM' (a space separator is also accepted)."""
    cleaned = text.strip().replace(" ", "T") if isinstance(text, str) else ""
    try:
        moment = datetime.fromisoformat(cleaned)
    except ValueError as exc:
        raise ValidationError(
            f"invalid moment (want YYYY-MM-DDTHH:MM): {text!r}"
        ) from exc
    if moment.tzinfo is not None or moment.second or moment.microsecond:
        raise ValidationError(
            f"moment must be naive local time to the minute: {text!r}"
        )
    return moment


def format_moment(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def _moment(text: Any) -> datetime:
    return datetime.fromisoformat(str(text))


def _now(now: datetime | None) -> datetime:
    return now or datetime.now().replace(second=0, microsecond=0)


def _minutes_between(start: Any, end: Any) -> int:
    if start is None or end is None:
        return 0
    start_moment = start if isinstance(start, datetime) else _moment(start)
    end_moment = end if isinstance(end, datetime) else _moment(end)
    return int((end_moment - start_moment).total_seconds() // 60)


def get_profile(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gauging_profiles", ref, "gauging profile")


def get_clearance(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gauging_clearances", ref, "gauging clearance")


def get_assessment(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gauging_assessments", ref, "clearance assessment")


def get_run(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gauging_runs", ref, "gauging run")


def get_finding(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gauging_run_findings", ref, "gauging finding")


def get_restriction(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "gauging_restrictions", ref, "gauging restriction")


def _child_rows(
    store: Store, table: str, fk_column: str, parent_id: int, order: str
) -> list[dict[str, Any]]:
    # Table, column and order come only from closed literals at the
    # call sites; the allowlist check fails loudly if that changes.
    safe_table = identifiers.table(table)
    safe_fk = identifiers.column(fk_column)
    safe_order = ", ".join(identifiers.column(c.strip()) for c in order.split(","))
    return store.all(
        f"SELECT * FROM {safe_table} WHERE {safe_fk} = ?"  # noqa: S608
        f" ORDER BY {safe_order}",
        (parent_id,),
    )


def _person_code(store: Store, person_id: Any) -> str | None:
    if person_id is None:
        return None
    return str(get_person(store, int(person_id))["code"])


def _require_active(person: dict[str, Any], what: str) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['code']} is {person['status']}; {what} is done" " by active staff"
        )


def _asset(
    store: Store,
    locomotive_ref: str | int | None,
    vehicle_ref: str | int | None,
) -> tuple[str, dict[str, Any]]:
    """Resolve exactly one of a locomotive / vehicle reference."""
    if (locomotive_ref is None) == (vehicle_ref is None):
        raise ValidationError("name exactly one of a locomotive or a vehicle")
    if locomotive_ref is not None:
        return "locomotive", get_locomotive(store, locomotive_ref)
    return "vehicle", get_vehicle(store, vehicle_ref)  # type: ignore[arg-type]


def _asset_columns(kind: str, asset_id: int) -> tuple[int | None, int | None]:
    return (asset_id, None) if kind == "locomotive" else (None, asset_id)


def _asset_of_row(store: Store, row: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if row["locomotive_id"] is not None:
        return "locomotive", get_locomotive(store, int(row["locomotive_id"]))
    return "vehicle", get_vehicle(store, int(row["vehicle_id"]))


def _require_not_withdrawn(kind: str, asset: dict[str, Any], what: str) -> None:
    if asset["status"] == "withdrawn":
        raise ConflictError(f"{kind} {asset['number']} is withdrawn; it is not {what}")


def margin_verdict(margin_mm: int) -> str:
    """The verdict one margin earns: foul, restricted or clear."""
    if margin_mm < 0:
        return "foul"
    if margin_mm < CLEAR_MARGIN_MM:
        return "restricted"
    return "clear"


def margin_speed_cap(margin_mm: int, section_limit_kmh: int) -> int | None:
    """Speed a margin allows over a section; None means prohibited."""
    if margin_mm < 0:
        return None
    if margin_mm >= CLEAR_MARGIN_MM:
        return section_limit_kmh
    for floor, cap in MARGIN_SPEED_CAPS:
        if margin_mm >= floor:
            return min(cap, section_limit_kmh)
    return min(MARGIN_SPEED_CAPS[-1][1], section_limit_kmh)


def half_width_at(points: list[tuple[int, int]], height_mm: int) -> int:
    """Envelope half-width at a height, interpolated conservatively.

    ``points`` are (height_mm, half_width_mm) sorted by height.
    Between measured points the width is linearly interpolated and
    rounded up; outside the measured range the nearest point's
    width stands, so an unmeasured roof curve never narrows the
    envelope on paper.
    """
    if not points:
        raise ValidationError("a profile with no points has no envelope")
    if height_mm <= points[0][0]:
        return points[0][1]
    if height_mm >= points[-1][0]:
        return points[-1][1]
    for (low_h, low_w), (high_h, high_w) in zip(points, points[1:], strict=False):
        if low_h <= height_mm <= high_h:
            span = high_h - low_h
            rise = (high_w - low_w) * (height_mm - low_h)
            # Ceiling division that also holds for a narrowing roof.
            interpolated = low_w + -(-rise // span)
            return int(interpolated)
    return points[-1][1]  # pragma: no cover - heights are covered above


def _profile_points(store: Store, profile_id: int) -> list[tuple[int, int]]:
    return [
        (int(r["height_mm"]), int(r["half_width_mm"]))
        for r in _child_rows(
            store, "gauging_profile_points", "profile_id", profile_id, "height_mm"
        )
    ]


def _clearance_points(store: Store, clearance_id: int) -> list[tuple[int, int]]:
    return [
        (int(r["height_mm"]), int(r["clearance_mm"]))
        for r in _child_rows(
            store,
            "gauging_clearance_points",
            "clearance_id",
            clearance_id,
            "height_mm",
        )
    ]


def clearance_margin(
    profile_points: list[tuple[int, int]],
    sway_mm: int,
    bounce_mm: int,
    clearance_points: list[tuple[int, int]],
    soffit_height_mm: int | None,
) -> tuple[int, int, int | None]:
    """Worst margin of a profile against one clearance.

    Returns (worst margin mm, height mm it occurs at, vertical
    margin mm or None).  Every surveyed point is checked against
    the dynamic envelope (half-width plus sway) at its height, and
    the soffit, where there is one, against the profile's top plus
    bounce.  The worst of the lot is the answer.
    """
    worst: int | None = None
    worst_height = 0
    for height_mm, clearance_mm in clearance_points:
        dynamic = half_width_at(profile_points, height_mm) + sway_mm
        margin = clearance_mm - dynamic
        if worst is None or margin < worst:
            worst, worst_height = margin, height_mm
    vertical: int | None = None
    if soffit_height_mm is not None:
        top_mm = profile_points[-1][0]
        vertical = soffit_height_mm - top_mm - bounce_mm
        if worst is None or vertical < worst:
            worst, worst_height = vertical, top_mm
    if worst is None:
        raise ValidationError("a clearance with no points cannot be assessed")
    return worst, worst_height, vertical


def _active_profile(store: Store, kind: str, asset_id: int) -> dict[str, Any] | None:
    column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
    return store.one(
        f"SELECT * FROM gauging_profiles WHERE {column} = ?"  # noqa: S608
        " AND status = 'active' ORDER BY id",
        (asset_id,),
    )


def _stale_assessments(
    store: Store,
    reason: str,
    *,
    profile_id: int | None = None,
    section_id: int | None = None,
) -> int:
    """Mark current assessments stale; returns how many fell."""
    sql = (
        "UPDATE gauging_assessments SET status = 'stale',"
        " stale_reason = ? WHERE status = 'current'"
    )
    params: list[Any] = [reason]
    if profile_id is not None:
        sql += " AND profile_id = ?"
        params.append(profile_id)
    if section_id is not None:
        sql += " AND section_id = ?"
        params.append(section_id)
    before = store.one(
        "SELECT COUNT(*) AS n FROM gauging_assessments"  # noqa: S608
        " WHERE status = 'current'"
        + (" AND profile_id = ?" if profile_id is not None else "")
        + (" AND section_id = ?" if section_id is not None else ""),
        tuple(params[1:]),
    )
    store.execute(sql, tuple(params))
    return int(before["n"]) if before else 0


def _profile_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    kind, asset = _asset_of_row(store, row)
    points = _profile_points(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "asset_kind": kind,
        "asset": asset["number"],
        "status": row["status"],
        "sway_mm": row["sway_mm"],
        "bounce_mm": row["bounce_mm"],
        "points": [
            {"height_mm": height, "half_width_mm": width} for height, width in points
        ],
        "point_count": len(points),
        "max_half_width_mm": max((w for _, w in points), default=None),
        "dynamic_half_width_mm": (
            max(w for _, w in points) + int(row["sway_mm"]) if points else None
        ),
        "top_height_mm": points[-1][0] if points else None,
        "measured_by": _person_code(store, row["measured_by_id"]),
        "measured_at": row["measured_at"],
        "approved_by": _person_code(store, row["approved_by_id"]),
        "approved_at": row["approved_at"],
        "withdrawn_at": row["withdrawn_at"],
        "withdraw_reason": row["withdraw_reason"] or None,
        "notes": row["notes"] or None,
        "current_assessments": int(
            (
                store.one(
                    "SELECT COUNT(*) AS n FROM gauging_assessments"
                    " WHERE profile_id = ? AND status = 'current'",
                    (row["id"],),
                )
                or {"n": 0}
            )["n"]
        ),
    }


def create_profile(
    store: Store,
    actor: str | None,
    *,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    measured_by_ref: str | int,
    sway_mm: int,
    bounce_mm: int = 0,
    points: list[tuple[int, int]] | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Start a draft profile from a measurement session.

    Points may ride along or be added while the profile is draft;
    nothing is assessed from a draft, so a half-measured envelope
    cannot clear a vehicle by accident.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(sway_mm, what="sway mm", low=0, high=150)
    require_int_range(bounce_mm, what="bounce mm", low=0, high=100)
    checked = _checked_points(points or [], what="profile point")
    for height_mm, half_width_mm in checked:
        require_int_range(height_mm, what="height mm", low=0, high=5000)
        require_int_range(half_width_mm, what="half-width mm", low=100, high=2500)
    with store.write():
        kind, asset = _asset(store, locomotive_ref, vehicle_ref)
        _require_not_withdrawn(kind, asset, "gauged")
        measurer = get_person(store, measured_by_ref)
        _require_active(measurer, "measuring a profile")
        loco_id, vehicle_id = _asset_columns(kind, int(asset["id"]))
        code = next_code(store, "gauging_profiles", "GPR")
        profile_id = store.execute(
            "INSERT INTO gauging_profiles (code, locomotive_id,"
            " vehicle_id, status, sway_mm, bounce_mm, measured_by_id,"
            " measured_at, notes, created_at)"
            " VALUES (?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?)",
            (
                code,
                loco_id,
                vehicle_id,
                sway_mm,
                bounce_mm,
                measurer["id"],
                format_moment(at),
                notes.strip(),
                now_iso(),
            ),
        )
        for height_mm, half_width_mm in checked:
            store.execute(
                "INSERT INTO gauging_profile_points (profile_id,"
                " height_mm, half_width_mm) VALUES (?, ?, ?)",
                (profile_id, height_mm, half_width_mm),
            )
        store.audit(
            actor,
            "gauging.profile_create",
            "gauging_profile",
            profile_id,
            {"code": code, "asset": asset["number"], "points": len(checked)},
        )
        return _profile_view(store, get_profile(store, profile_id))


def _checked_points(
    points: list[tuple[int, int]], *, what: str
) -> list[tuple[int, int]]:
    checked: list[tuple[int, int]] = []
    seen: set[int] = set()
    for height_mm, width_mm in points:
        require_int_range(height_mm, what=f"{what} height mm", low=0, high=6000)
        require_int_range(width_mm, what=f"{what} width mm", low=100, high=6000)
        if height_mm in seen:
            raise ValidationError(
                f"two {what}s at height {height_mm}mm; one height," " one measurement"
            )
        seen.add(height_mm)
        checked.append((height_mm, width_mm))
    return sorted(checked)


def add_profile_point(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    height_mm: int,
    half_width_mm: int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Add one measured point to a draft profile."""
    actor = require_actor(actor)
    _now(at)
    require_int_range(height_mm, what="height mm", low=0, high=5000)
    require_int_range(half_width_mm, what="half-width mm", low=100, high=2500)
    with store.write():
        row = get_profile(store, ref)
        if row["status"] != "draft":
            raise ConflictError(
                f"{row['code']} is {row['status']}; points are added"
                " to a draft, an approved envelope is not edited"
            )
        try:
            store.execute(
                "INSERT INTO gauging_profile_points (profile_id,"
                " height_mm, half_width_mm) VALUES (?, ?, ?)",
                (row["id"], height_mm, half_width_mm),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"{row['code']} already has a point at {height_mm}mm"
            ) from exc
        store.audit(
            actor,
            "gauging.profile_point",
            "gauging_profile",
            int(row["id"]),
            {"code": row["code"], "height_mm": height_mm},
        )
        return _profile_view(store, get_profile(store, int(row["id"])))


def remove_profile_point(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    height_mm: int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Remove a mis-measured point from a draft profile."""
    actor = require_actor(actor)
    _now(at)
    with store.write():
        row = get_profile(store, ref)
        if row["status"] != "draft":
            raise ConflictError(
                f"{row['code']} is {row['status']}; points are removed"
                " from a draft only"
            )
        existing = store.one(
            "SELECT id FROM gauging_profile_points"
            " WHERE profile_id = ? AND height_mm = ?",
            (row["id"], height_mm),
        )
        if existing is None:
            raise ValidationError(
                f"{row['code']} has no point at {height_mm}mm to remove"
            )
        store.execute(
            "DELETE FROM gauging_profile_points WHERE id = ?", (existing["id"],)
        )
        store.audit(
            actor,
            "gauging.profile_point_remove",
            "gauging_profile",
            int(row["id"]),
            {"code": row["code"], "height_mm": height_mm},
        )
        return _profile_view(store, get_profile(store, int(row["id"])))


def _profile_problems(points: list[tuple[int, int]]) -> list[str]:
    problems: list[str] = []
    if len(points) < MIN_PROFILE_POINTS:
        problems.append(
            f"{len(points)} measured points, at least"
            f" {MIN_PROFILE_POINTS} are needed"
        )
    if points and points[0][0] > PROFILE_LOWEST_POINT_MAX_MM:
        problems.append(
            f"lowest point at {points[0][0]}mm; the envelope is"
            f" measured at or below {PROFILE_LOWEST_POINT_MAX_MM}mm"
            " (footsteps and cylinders live down there)"
        )
    if points and points[-1][0] < PROFILE_HIGHEST_POINT_MIN_MM:
        problems.append(
            f"highest point at {points[-1][0]}mm; the roof curve is"
            f" measured to at least {PROFILE_HIGHEST_POINT_MIN_MM}mm"
        )
    return problems


def approve_profile(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    approved_by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Approve a draft profile, superseding the asset's old one.

    The approver is a structures examiner in date and is not the
    measurer: the person who held the tape does not sign their own
    envelope into the register.  Assessments made from the
    superseded profile go stale in the same transaction.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_profile(store, ref)
        check_transition("gauging profile", row["status"], "active", PROFILE_STATUSES)
        approver = get_person(store, approved_by_ref)
        require_competency(store, approver, "structures_examiner", at.date())
        if int(approver["id"]) == int(row["measured_by_id"]):
            raise ConflictError(
                f"{approver['code']} measured {row['code']}; approval"
                " is by a structures examiner who did not hold the tape"
            )
        if at < _moment(row["measured_at"]):
            raise ValidationError(
                f"approval at {format_moment(at)} is before the"
                f" measurement {row['measured_at']}"
            )
        problems = _profile_problems(_profile_points(store, int(row["id"])))
        if problems:
            raise ConflictError(
                f"{row['code']} is not approvable: {'; '.join(problems)}"
            )
        kind, asset = _asset_of_row(store, row)
        _require_not_withdrawn(kind, asset, "gauged")
        previous = _active_profile(store, kind, int(asset["id"]))
        if previous is not None:
            store.execute(
                "UPDATE gauging_profiles SET status = 'superseded'" " WHERE id = ?",
                (previous["id"],),
            )
            _stale_assessments(
                store,
                f"profile {previous['code']} superseded by {row['code']}",
                profile_id=int(previous["id"]),
            )
        store.execute(
            "UPDATE gauging_profiles SET status = 'active',"
            " approved_by_id = ?, approved_at = ? WHERE id = ?",
            (approver["id"], format_moment(at), row["id"]),
        )
        store.audit(
            actor,
            "gauging.profile_approve",
            "gauging_profile",
            int(row["id"]),
            {
                "code": row["code"],
                "asset": asset["number"],
                "superseded": previous["code"] if previous else None,
            },
        )
        view = _profile_view(store, get_profile(store, int(row["id"])))
        view["superseded_profile"] = previous["code"] if previous else None
        return view


def withdraw_profile(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Withdraw a draft or active profile; its assessments go stale."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="withdrawal reason", max_len=300)
    with store.write():
        row = get_profile(store, ref)
        check_transition(
            "gauging profile", row["status"], "withdrawn", PROFILE_STATUSES
        )
        if at < _moment(row["measured_at"]):
            raise ValidationError(
                f"withdrawal at {format_moment(at)} is before the"
                f" measurement {row['measured_at']}"
            )
        store.execute(
            "UPDATE gauging_profiles SET status = 'withdrawn',"
            " withdrawn_at = ?, withdraw_reason = ? WHERE id = ?",
            (format_moment(at), reason, row["id"]),
        )
        staled = _stale_assessments(
            store,
            f"profile {row['code']} withdrawn: {reason}",
            profile_id=int(row["id"]),
        )
        store.audit(
            actor,
            "gauging.profile_withdraw",
            "gauging_profile",
            int(row["id"]),
            {"code": row["code"], "reason": reason, "staled": staled},
        )
        view = _profile_view(store, get_profile(store, int(row["id"])))
        view["assessments_staled"] = staled
        return view


def list_profiles(
    store: Store,
    *,
    status: str | None = None,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(PROFILE_STATUSES), "profile status")
    sql = "SELECT * FROM gauging_profiles WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if locomotive_ref is not None or vehicle_ref is not None:
        kind, asset = _asset(store, locomotive_ref, vehicle_ref)
        column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
        sql += f" AND {column} = ?"  # noqa: S608
        params.append(asset["id"])
    sql += " ORDER BY code"
    return [_profile_view(store, r) for r in store.all(sql, tuple(params))]


def show_profile(store: Store, ref: str | int) -> dict[str, Any]:
    row = get_profile(store, ref)
    view = _profile_view(store, row)
    view["problems"] = (
        _profile_problems(_profile_points(store, int(row["id"])))
        if row["status"] == "draft"
        else []
    )
    view["assessments"] = [
        _assessment_view(store, r)
        for r in store.all(
            "SELECT * FROM gauging_assessments WHERE profile_id = ?"
            " ORDER BY assessed_at, id",
            (row["id"],),
        )
    ]
    return view


def _clearance_place(
    store: Store, row: dict[str, Any]
) -> tuple[str | None, str | None]:
    section = (
        str(get_section(store, int(row["section_id"]))["code"])
        if row["section_id"] is not None
        else None
    )
    station = (
        str(get_station(store, int(row["station_id"]))["code"])
        if row["station_id"] is not None
        else None
    )
    return section, station


def _clearance_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    section, station = _clearance_place(store, row)
    structure = (
        str(get_structure(store, int(row["structure_id"]))["code"])
        if row["structure_id"] is not None
        else None
    )
    points = _clearance_points(store, int(row["id"]))
    due = parse_stored_date(row["resurvey_due_on"])
    overdue = row["status"] == "current" and due < on
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "name": row["name"],
        "section": section,
        "station": station,
        "structure": structure,
        "milepost_m": row["milepost_m"],
        "side": row["side"],
        "soffit_height_mm": row["soffit_height_mm"],
        "status": row["status"],
        "points": [
            {"height_mm": height, "clearance_mm": clearance}
            for height, clearance in points
        ],
        "point_count": len(points),
        "tightest_clearance_mm": (min(c for _, c in points) if points else None),
        "surveyed_by": _person_code(store, row["surveyed_by_id"]),
        "surveyed_at": row["surveyed_at"],
        "resurvey_due_on": row["resurvey_due_on"],
        "resurvey_overdue": overdue,
        "resurvey_due_soon": (
            row["status"] == "current"
            and not overdue
            and (due - on).days <= SURVEY_WARN_DAYS
        ),
        "days_to_resurvey": (due - on).days,
        "superseded_by": (
            str(get_clearance(store, int(row["superseded_by_id"]))["code"])
            if row["superseded_by_id"] is not None
            else None
        ),
        "invalidated_at": row["invalidated_at"],
        "invalidate_reason": row["invalidate_reason"] or None,
        "notes": row["notes"] or None,
    }


def survey_clearance(
    store: Store,
    actor: str | None,
    *,
    kind: str,
    name: str,
    milepost_m: int,
    side: str,
    surveyed_by_ref: str | int,
    points: list[tuple[int, int]],
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    structure_ref: str | int | None = None,
    soffit_height_mm: int | None = None,
    resurvey_due_on: date | None = None,
    supersedes_ref: str | int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Survey one lineside obstruction onto the register.

    The obstruction stands somewhere real: on a section, between
    its end stations' mileposts, or at a station, within a
    kilometre of it -- and a linked structure must stand at the
    same place.  Surveying afresh supersedes the old survey of
    the same obstruction and stales the assessments that read it;
    a brand-new clearance on a section stales them too, because
    the section has one more thing to hit than they knew about.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, CLEARANCE_KINDS, "clearance kind")
    side = require_choice(side, SIDES, "side")
    name = require_text(name, what="clearance name", max_len=120)
    require_int_range(milepost_m, what="milepost m", low=0, high=10_000_000)
    if kind in SOFFIT_KINDS and soffit_height_mm is None:
        raise ValidationError(
            f"a {kind} clearance needs its soffit height; the roof"
            " is half the question"
        )
    if soffit_height_mm is not None:
        require_int_range(
            soffit_height_mm, what="soffit height mm", low=2500, high=8000
        )
    if kind == "platform" and side == "both":
        raise ValidationError(
            "a platform edge is on one side; survey each face" " separately"
        )
    checked = _checked_points(points, what="clearance point")
    if len(checked) < MIN_CLEARANCE_POINTS:
        raise ValidationError(
            f"a clearance survey needs at least"
            f" {MIN_CLEARANCE_POINTS} measured points"
        )
    for _height, clearance_mm in checked:
        require_int_range(clearance_mm, what="clearance mm", low=500, high=6000)
    due = resurvey_due_on or add_months(at.date(), RESURVEY_MONTHS)
    if due <= at.date():
        raise ValidationError(
            f"re-survey due {due.isoformat()} is not after the survey"
            f" {at.date().isoformat()}"
        )
    if (section_ref is None) == (station_ref is None):
        raise ValidationError("name exactly one of a section or a station")
    with store.write():
        surveyor = get_person(store, surveyed_by_ref)
        _require_active(surveyor, "surveying clearances")
        section_id = station_id = None
        section = station = None
        if section_ref is not None:
            section = get_section(store, section_ref)
            ends = [
                get_station(store, int(section["from_station_id"])),
                get_station(store, int(section["to_station_id"])),
            ]
            low = min(int(s["milepost_m"]) for s in ends)
            high = max(int(s["milepost_m"]) for s in ends)
            if not low <= milepost_m <= high:
                raise ConflictError(
                    f"milepost {milepost_m}m is not on section"
                    f" {section['code']} ({low}-{high}m)"
                )
            section_id = int(section["id"])
        else:
            station = get_station(store, station_ref)  # type: ignore[arg-type]
            if abs(milepost_m - int(station["milepost_m"])) > 1000:
                raise ConflictError(
                    f"milepost {milepost_m}m is over a kilometre from"
                    f" station {station['code']}"
                )
            station_id = int(station["id"])
        structure_id = None
        if structure_ref is not None:
            structure = get_structure(store, structure_ref)
            if structure["status"] != "active":
                raise ConflictError(
                    f"structure {structure['code']} is"
                    f" {structure['status']}; its clearance is not"
                    " surveyed while it is closed"
                )
            if section_id is not None and structure["section_id"] != section_id:
                raise ValidationError(
                    f"structure {structure['code']} does not stand on"
                    f" section {section['code'] if section else ''}"
                )
            if station_id is not None and structure["station_id"] != station_id:
                raise ValidationError(
                    f"structure {structure['code']} does not stand at"
                    f" station {station['code'] if station else ''}"
                )
            structure_id = int(structure["id"])
        superseded = None
        if supersedes_ref is not None:
            superseded = get_clearance(store, supersedes_ref)
            if superseded["status"] != "current":
                raise ConflictError(
                    f"{superseded['code']} is {superseded['status']};"
                    " only a current survey is superseded"
                )
            if (
                superseded["section_id"] != section_id
                or superseded["station_id"] != station_id
            ):
                raise ValidationError(
                    f"{superseded['code']} stands elsewhere; a re-survey"
                    " supersedes the same obstruction in the same place"
                )
            if at < _moment(superseded["surveyed_at"]):
                raise ValidationError(
                    f"re-survey at {format_moment(at)} is before the"
                    f" survey it replaces {superseded['surveyed_at']}"
                )
        code = next_code(store, "gauging_clearances", "GCL")
        clearance_id = store.execute(
            "INSERT INTO gauging_clearances (code, kind, name,"
            " section_id, station_id, structure_id, milepost_m, side,"
            " soffit_height_mm, status, surveyed_by_id, surveyed_at,"
            " resurvey_due_on, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'current', ?, ?, ?,"
            " ?, ?)",
            (
                code,
                kind,
                name,
                section_id,
                station_id,
                structure_id,
                milepost_m,
                side,
                soffit_height_mm,
                surveyor["id"],
                format_moment(at),
                due.isoformat(),
                notes.strip(),
                now_iso(),
            ),
        )
        for height_mm, clearance_mm in checked:
            store.execute(
                "INSERT INTO gauging_clearance_points (clearance_id,"
                " height_mm, clearance_mm) VALUES (?, ?, ?)",
                (clearance_id, height_mm, clearance_mm),
            )
        if superseded is not None:
            store.execute(
                "UPDATE gauging_clearances SET status = 'superseded',"
                " superseded_by_id = ? WHERE id = ?",
                (clearance_id, superseded["id"]),
            )
        staled = _stale_for_clearance_place(
            store,
            section_id=section_id,
            station_id=station_id,
            reason=(
                f"clearance {code} surveyed"
                + (
                    f" superseding {superseded['code']}"
                    if superseded is not None
                    else ""
                )
            ),
        )
        store.audit(
            actor,
            "gauging.clearance_survey",
            "gauging_clearance",
            clearance_id,
            {"code": code, "kind": kind, "name": name, "staled": staled},
        )
        view = _clearance_view(store, get_clearance(store, clearance_id), at.date())
        view["superseded_clearance"] = (
            superseded["code"] if superseded is not None else None
        )
        view["assessments_staled"] = staled
        return view


def _sections_for_place(
    store: Store, *, section_id: int | None, station_id: int | None
) -> list[int]:
    """Sections whose assessments read a clearance at this place."""
    if section_id is not None:
        return [section_id]
    return [
        int(r["id"])
        for r in store.all(
            "SELECT id FROM sections WHERE from_station_id = ?"
            " OR to_station_id = ? ORDER BY id",
            (station_id, station_id),
        )
    ]


def _stale_for_clearance_place(
    store: Store,
    *,
    section_id: int | None,
    station_id: int | None,
    reason: str,
) -> int:
    total = 0
    for affected in _sections_for_place(
        store, section_id=section_id, station_id=station_id
    ):
        total += _stale_assessments(store, reason, section_id=affected)
    return total


def invalidate_clearance(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Strike a survey off: the obstruction moved, or was struck.

    An invalidated clearance no longer counts in assessments and
    the section's current assessments go stale; until it is
    re-surveyed the register answers ``unknown`` for want of a
    trustworthy measurement, which is the safe answer.
    """
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="invalidation reason", max_len=300)
    with store.write():
        row = get_clearance(store, ref)
        if row["status"] != "current":
            raise ConflictError(
                f"{row['code']} is {row['status']}; only a current"
                " survey is invalidated"
            )
        if at < _moment(row["surveyed_at"]):
            raise ValidationError(
                f"invalidation at {format_moment(at)} is before the"
                f" survey {row['surveyed_at']}"
            )
        store.execute(
            "UPDATE gauging_clearances SET status = 'invalidated',"
            " invalidated_at = ?, invalidate_reason = ? WHERE id = ?",
            (format_moment(at), reason, row["id"]),
        )
        staled = _stale_for_clearance_place(
            store,
            section_id=row["section_id"],
            station_id=row["station_id"],
            reason=f"clearance {row['code']} invalidated: {reason}",
        )
        store.audit(
            actor,
            "gauging.clearance_invalidate",
            "gauging_clearance",
            int(row["id"]),
            {"code": row["code"], "reason": reason, "staled": staled},
        )
        view = _clearance_view(store, get_clearance(store, int(row["id"])), at.date())
        view["assessments_staled"] = staled
        return view


def record_track_work(
    store: Store,
    actor: str | None,
    *,
    section_ref: str | int,
    kind: str,
    description: str,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record track work that moves the railway under its structures.

    Tamping, relaying and slewing all shift the track centreline
    or rail level, so every current clearance on the section (and
    at its end stations) owes a re-survey within
    ``TRACK_WORK_RESURVEY_DAYS`` and the section's assessments go
    stale at once -- they were computed against a railway that no
    longer quite exists.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, TRACK_WORK_KINDS, "track work kind")
    description = require_text(description, what="track work description")
    with store.write():
        section = get_section(store, section_ref)
        by = get_person(store, by_ref)
        _require_active(by, "recording track work")
        due = at.date() + timedelta(days=TRACK_WORK_RESURVEY_DAYS)
        rows = _section_clearances(store, section, current_only=True)
        pulled_in = 0
        for row in rows:
            if parse_stored_date(row["resurvey_due_on"]) > due:
                store.execute(
                    "UPDATE gauging_clearances SET resurvey_due_on = ?" " WHERE id = ?",
                    (due.isoformat(), row["id"]),
                )
                pulled_in += 1
        staled = _stale_assessments(
            store,
            f"track work ({kind}) on {section['code']}"
            f" {at.date().isoformat()}: {description}",
            section_id=int(section["id"]),
        )
        store.audit(
            actor,
            "gauging.track_work",
            "section",
            int(section["id"]),
            {
                "section": section["code"],
                "kind": kind,
                "clearances_pulled_in": pulled_in,
                "staled": staled,
            },
        )
        return {
            "section": section["code"],
            "kind": kind,
            "description": description,
            "by": by["code"],
            "at": format_moment(at),
            "resurvey_due_on": due.isoformat(),
            "clearances_affected": len(rows),
            "clearances_pulled_in": pulled_in,
            "assessments_staled": staled,
            "clearances": [r["code"] for r in rows],
        }


def _section_clearances(
    store: Store, section: dict[str, Any], *, current_only: bool = False
) -> list[dict[str, Any]]:
    """Clearances an assessment over this section must answer for.

    Those surveyed on the section itself plus those at its two end
    stations -- a platform face at the terminus fouls a train just
    as surely as a bridge halfway along.
    """
    sql = (
        "SELECT * FROM gauging_clearances WHERE (section_id = ?"
        " OR station_id IN (?, ?))"
    )
    params: list[Any] = [
        section["id"],
        section["from_station_id"],
        section["to_station_id"],
    ]
    if current_only:
        sql += " AND status = 'current'"
    sql += " ORDER BY milepost_m, code"
    return store.all(sql, tuple(params))


def list_clearances(
    store: Store,
    *,
    status: str | None = None,
    kind: str | None = None,
    section_ref: str | int | None = None,
    station_ref: str | int | None = None,
    overdue_only: bool = False,
    on: date | None = None,
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, CLEARANCE_STATUSES, "clearance status")
    if kind is not None:
        require_choice(kind, CLEARANCE_KINDS, "clearance kind")
    if section_ref is not None and station_ref is not None:
        raise ValidationError("filter by a section or a station, not both")
    sql = "SELECT * FROM gauging_clearances WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if section_ref is not None:
        section = get_section(store, section_ref)
        sql += " AND (section_id = ? OR station_id IN (?, ?))"
        params.extend(
            [section["id"], section["from_station_id"], section["to_station_id"]]
        )
    if station_ref is not None:
        sql += " AND station_id = ?"
        params.append(get_station(store, station_ref)["id"])
    if overdue_only:
        sql += " AND status = 'current' AND resurvey_due_on < ?"
        params.append(on.isoformat())
    sql += " ORDER BY milepost_m, code"
    return [_clearance_view(store, r, on) for r in store.all(sql, tuple(params))]


def show_clearance(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    on = on or date.today()
    row = get_clearance(store, ref)
    view = _clearance_view(store, row, on)
    view["assessment_lines"] = [
        {
            "assessment": get_assessment(store, int(line["assessment_id"]))["code"],
            "verdict": line["verdict"],
            "worst_margin_mm": line["worst_margin_mm"],
            "at_height_mm": line["at_height_mm"],
            "vertical_margin_mm": line["vertical_margin_mm"],
        }
        for line in store.all(
            "SELECT * FROM gauging_assessment_lines"
            " WHERE clearance_id = ? ORDER BY id",
            (row["id"],),
        )
    ]
    view["findings"] = [
        _finding_view(store, f)
        for f in store.all(
            "SELECT * FROM gauging_run_findings WHERE clearance_id = ?"
            " ORDER BY found_at, id",
            (row["id"],),
        )
    ]
    return view


def _assessment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    profile = get_profile(store, int(row["profile_id"]))
    kind, asset = _asset_of_row(store, profile)
    section = get_section(store, int(row["section_id"]))
    worst = (
        get_clearance(store, int(row["worst_clearance_id"]))
        if row["worst_clearance_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "profile": profile["code"],
        "profile_status": profile["status"],
        "asset_kind": kind,
        "asset": asset["number"],
        "section": section["code"],
        "section_speed_limit_kmh": section["speed_limit_kmh"],
        "status": row["status"],
        "verdict": row["verdict"],
        "worst_margin_mm": row["worst_margin_mm"],
        "worst_clearance": worst["code"] if worst else None,
        "worst_clearance_name": worst["name"] if worst else None,
        "max_speed_kmh": row["max_speed_kmh"],
        "clearances_checked": row["clearances_checked"],
        "stale_clearances": row["stale_clearances"],
        "assessed_by": _person_code(store, row["assessed_by_id"]),
        "assessed_at": row["assessed_at"],
        "stale_reason": row["stale_reason"] or None,
        "notes": row["notes"] or None,
    }


def assess(
    store: Store,
    actor: str | None,
    *,
    profile_ref: str | int,
    section_ref: str | int,
    assessed_by_ref: str | int,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Assess one approved profile over one section.

    Every current clearance on the section and at its end stations
    gets a line; the worst margin wins the verdict and the speed
    cap.  No current clearances is ``unknown``, not clear.  An
    overdue survey among those checked caps the verdict at
    restricted: the measurements may have moved since.  The
    previous current assessment for the pair is superseded.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        profile = get_profile(store, profile_ref)
        if profile["status"] != "active":
            raise ConflictError(
                f"{profile['code']} is {profile['status']}; only an"
                " approved profile is assessed"
            )
        section = get_section(store, section_ref)
        assessor = get_person(store, assessed_by_ref)
        require_competency(store, assessor, "structures_examiner", at.date())
        if at < _moment(profile["approved_at"]):
            raise ValidationError(
                f"assessment at {format_moment(at)} is before the"
                f" profile was approved {profile['approved_at']}"
            )
        points = _profile_points(store, int(profile["id"]))
        clearances = _section_clearances(store, section, current_only=True)
        lines: list[dict[str, Any]] = []
        stale = 0
        for clearance in clearances:
            margin, height, vertical = clearance_margin(
                points,
                int(profile["sway_mm"]),
                int(profile["bounce_mm"]),
                _clearance_points(store, int(clearance["id"])),
                clearance["soffit_height_mm"],
            )
            if parse_stored_date(clearance["resurvey_due_on"]) < at.date():
                stale += 1
            lines.append(
                {
                    "clearance": clearance,
                    "verdict": margin_verdict(margin),
                    "worst_margin_mm": margin,
                    "at_height_mm": height,
                    "vertical_margin_mm": vertical,
                }
            )
        section_limit = int(section["speed_limit_kmh"])
        if lines:
            worst_line = min(lines, key=lambda line: line["worst_margin_mm"])
            worst_margin = int(worst_line["worst_margin_mm"])
            verdict = margin_verdict(worst_margin)
            cap = margin_speed_cap(worst_margin, section_limit)
            if stale and verdict == "clear":
                verdict = "restricted"
                cap = min(STALE_CLEARANCE_CAP_KMH, section_limit)
            worst_clearance_id = int(worst_line["clearance"]["id"])
        else:
            worst_margin = None
            verdict = "unknown"
            cap = None
            worst_clearance_id = None
        # The pair's live assessment may already be stale (a fresh
        # survey stales it); either way the new assessment
        # supersedes it, so the register never shows two live
        # verdicts for one profile over one section.
        previous = store.one(
            "SELECT * FROM gauging_assessments WHERE profile_id = ?"
            " AND section_id = ? AND status IN ('current', 'stale')"
            " ORDER BY id DESC LIMIT 1",
            (profile["id"], section["id"]),
        )
        if previous is not None:
            store.execute(
                "UPDATE gauging_assessments SET status = 'superseded'" " WHERE id = ?",
                (previous["id"],),
            )
        code = next_code(store, "gauging_assessments", "GAS")
        assessment_id = store.execute(
            "INSERT INTO gauging_assessments (code, profile_id,"
            " section_id, status, verdict, worst_margin_mm,"
            " worst_clearance_id, max_speed_kmh, clearances_checked,"
            " stale_clearances, assessed_by_id, assessed_at, notes,"
            " created_at) VALUES (?, ?, ?, 'current', ?, ?, ?, ?, ?,"
            " ?, ?, ?, ?, ?)",
            (
                code,
                profile["id"],
                section["id"],
                verdict,
                worst_margin,
                worst_clearance_id,
                cap,
                len(lines),
                stale,
                assessor["id"],
                format_moment(at),
                notes.strip(),
                now_iso(),
            ),
        )
        for line in lines:
            store.execute(
                "INSERT INTO gauging_assessment_lines (assessment_id,"
                " clearance_id, verdict, worst_margin_mm,"
                " at_height_mm, vertical_margin_mm)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    assessment_id,
                    line["clearance"]["id"],
                    line["verdict"],
                    line["worst_margin_mm"],
                    line["at_height_mm"],
                    line["vertical_margin_mm"],
                ),
            )
        store.audit(
            actor,
            "gauging.assess",
            "gauging_assessment",
            assessment_id,
            {
                "code": code,
                "profile": profile["code"],
                "section": section["code"],
                "verdict": verdict,
                "worst_margin_mm": worst_margin,
            },
        )
        view = _assessment_view(store, get_assessment(store, assessment_id))
        view["lines"] = [
            {
                "clearance": line["clearance"]["code"],
                "clearance_name": line["clearance"]["name"],
                "kind": line["clearance"]["kind"],
                "verdict": line["verdict"],
                "worst_margin_mm": line["worst_margin_mm"],
                "at_height_mm": line["at_height_mm"],
                "vertical_margin_mm": line["vertical_margin_mm"],
            }
            for line in sorted(lines, key=lambda item: item["worst_margin_mm"])
        ]
        view["superseded_assessment"] = (
            previous["code"] if previous is not None else None
        )
        return view


def list_assessments(
    store: Store,
    *,
    status: str | None = None,
    verdict: str | None = None,
    section_ref: str | int | None = None,
    profile_ref: str | int | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ASSESSMENT_STATUSES, "assessment status")
    if verdict is not None:
        require_choice(verdict, VERDICTS, "verdict")
    sql = "SELECT * FROM gauging_assessments WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if verdict is not None:
        sql += " AND verdict = ?"
        params.append(verdict)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if profile_ref is not None:
        sql += " AND profile_id = ?"
        params.append(get_profile(store, profile_ref)["id"])
    sql += " ORDER BY assessed_at, id"
    return [_assessment_view(store, r) for r in store.all(sql, tuple(params))]


def show_assessment(store: Store, ref: str | int) -> dict[str, Any]:
    row = get_assessment(store, ref)
    view = _assessment_view(store, row)
    view["lines"] = [
        {
            "clearance": get_clearance(store, int(line["clearance_id"]))["code"],
            "clearance_name": get_clearance(store, int(line["clearance_id"]))["name"],
            "verdict": line["verdict"],
            "worst_margin_mm": line["worst_margin_mm"],
            "at_height_mm": line["at_height_mm"],
            "vertical_margin_mm": line["vertical_margin_mm"],
        }
        for line in store.all(
            "SELECT * FROM gauging_assessment_lines"
            " WHERE assessment_id = ? ORDER BY worst_margin_mm, id",
            (row["id"],),
        )
    ]
    return view


def _restriction_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    kind, asset = _asset_of_row(store, row)
    return {
        "id": row["id"],
        "code": row["code"],
        "asset_kind": kind,
        "asset": asset["number"],
        "section": get_section(store, int(row["section_id"]))["code"],
        "kind": row["kind"],
        "max_speed_kmh": row["max_speed_kmh"],
        "reason": row["reason"],
        "status": row["status"],
        "imposed_by": _person_code(store, row["imposed_by_id"]),
        "imposed_at": row["imposed_at"],
        "expires_on": row["expires_on"],
        "lifted_by": _person_code(store, row["lifted_by_id"]),
        "lifted_at": row["lifted_at"],
        "lift_reason": row["lift_reason"] or None,
    }


def impose_restriction(
    store: Store,
    actor: str | None,
    *,
    section_ref: str | int,
    kind: str,
    reason: str,
    imposed_by_ref: str | int,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    max_speed_kmh: int | None = None,
    expires_on: date | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Impose a manual speed restriction or prohibition.

    Manual restrictions are for what the arithmetic does not know
    -- a leaning lineside hut, a visiting vehicle under escort --
    and they bind alongside the derived verdict, worst fact wins.
    A speed restriction at or above the section limit restricts
    nothing and is refused as paperwork, not safety.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, RESTRICTION_KINDS, "restriction kind")
    reason = require_text(reason, what="restriction reason", max_len=300)
    if kind == "speed":
        if max_speed_kmh is None:
            raise ValidationError("a speed restriction needs its speed")
        require_int_range(max_speed_kmh, what="max speed km/h", low=5, high=160)
    elif max_speed_kmh is not None:
        raise ValidationError("a prohibition has no speed; the asset does not run")
    if expires_on is not None and expires_on <= at.date():
        raise ValidationError(
            f"expiry {expires_on.isoformat()} is not after" f" {at.date().isoformat()}"
        )
    with store.write():
        asset_kind, asset = _asset(store, locomotive_ref, vehicle_ref)
        section = get_section(store, section_ref)
        imposer = get_person(store, imposed_by_ref)
        require_competency(store, imposer, "structures_examiner", at.date())
        if kind == "speed" and max_speed_kmh is not None:
            if max_speed_kmh >= int(section["speed_limit_kmh"]):
                raise ValidationError(
                    f"{max_speed_kmh}km/h does not restrict section"
                    f" {section['code']} (limit"
                    f" {section['speed_limit_kmh']}km/h)"
                )
        loco_id, vehicle_id = _asset_columns(asset_kind, int(asset["id"]))
        code = next_code(store, "gauging_restrictions", "GRS")
        restriction_id = store.execute(
            "INSERT INTO gauging_restrictions (code, locomotive_id,"
            " vehicle_id, section_id, kind, max_speed_kmh, reason,"
            " status, imposed_by_id, imposed_at, expires_on,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?,"
            " ?, ?, ?)",
            (
                code,
                loco_id,
                vehicle_id,
                section["id"],
                kind,
                max_speed_kmh,
                reason,
                imposer["id"],
                format_moment(at),
                expires_on.isoformat() if expires_on else None,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "gauging.restriction_impose",
            "gauging_restriction",
            restriction_id,
            {"code": code, "asset": asset["number"], "kind": kind},
        )
        return _restriction_view(store, get_restriction(store, restriction_id))


def lift_restriction(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    lifted_by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Lift a manual restriction, with the reason on the record."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="lift reason", max_len=300)
    with store.write():
        row = get_restriction(store, ref)
        if row["status"] != "active":
            raise ConflictError(f"{row['code']} is already {row['status']}")
        lifter = get_person(store, lifted_by_ref)
        require_competency(store, lifter, "structures_examiner", at.date())
        if at < _moment(row["imposed_at"]):
            raise ValidationError(
                f"lift at {format_moment(at)} is before the"
                f" restriction was imposed {row['imposed_at']}"
            )
        store.execute(
            "UPDATE gauging_restrictions SET status = 'lifted',"
            " lifted_by_id = ?, lifted_at = ?, lift_reason = ?"
            " WHERE id = ?",
            (lifter["id"], format_moment(at), reason, row["id"]),
        )
        store.audit(
            actor,
            "gauging.restriction_lift",
            "gauging_restriction",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _restriction_view(store, get_restriction(store, int(row["id"])))


def list_restrictions(
    store: Store,
    *,
    status: str | None = None,
    section_ref: str | int | None = None,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ("active", "lifted"), "restriction status")
    sql = "SELECT * FROM gauging_restrictions WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if locomotive_ref is not None or vehicle_ref is not None:
        kind, asset = _asset(store, locomotive_ref, vehicle_ref)
        column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
        sql += f" AND {column} = ?"  # noqa: S608
        params.append(asset["id"])
    if on is not None:
        sql += " AND (expires_on IS NULL OR expires_on >= ?)"
        params.append(on.isoformat())
    sql += " ORDER BY imposed_at, id"
    return [_restriction_view(store, r) for r in store.all(sql, tuple(params))]


def _active_restrictions(
    store: Store, kind: str, asset_id: int, section_id: int, on: date
) -> list[dict[str, Any]]:
    column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
    return store.all(
        f"SELECT * FROM gauging_restrictions WHERE {column} = ?"  # noqa: S608
        " AND section_id = ? AND status = 'active'"
        " AND substr(imposed_at, 1, 10) <= ?"
        " AND (expires_on IS NULL OR expires_on >= ?)"
        " ORDER BY imposed_at, id",
        (asset_id, section_id, on.isoformat(), on.isoformat()),
    )


def clearance_for(
    store: Store,
    *,
    section_ref: str | int,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Is this asset cleared over this section, and at what speed?

    The register's one question, answered worst-fact-wins from the
    asset's active profile, the current assessment of that profile
    over the section, manual restrictions in force on the date,
    the section limit and the asset's own maximum.  No profile, no
    current assessment, an unknown or foul verdict, or a manual
    prohibition all answer not cleared, with the reason named.
    """
    on = on or date.today()
    kind, asset = _asset(store, locomotive_ref, vehicle_ref)
    section = get_section(store, section_ref)
    reasons: list[str] = []
    warnings: list[str] = []
    profile = _active_profile(store, kind, int(asset["id"]))
    assessment: dict[str, Any] | None = None
    verdict = "unknown"
    cap: int | None = None
    if asset["status"] == "withdrawn":
        reasons.append(f"{asset['number']} is withdrawn")
    if profile is None:
        reasons.append(
            f"{asset['number']} has no approved gauging profile;"
            " an unmeasured vehicle is not cleared anywhere"
        )
    else:
        assessment = store.one(
            "SELECT * FROM gauging_assessments WHERE profile_id = ?"
            " AND section_id = ? AND status = 'current'",
            (profile["id"], section["id"]),
        )
        if assessment is None:
            stale = store.one(
                "SELECT * FROM gauging_assessments WHERE profile_id = ?"
                " AND section_id = ? AND status = 'stale'"
                " ORDER BY assessed_at DESC, id DESC",
                (profile["id"], section["id"]),
            )
            if stale is not None:
                reasons.append(
                    f"assessment {stale['code']} is stale"
                    f" ({stale['stale_reason']}); re-assess before"
                    " running"
                )
            else:
                reasons.append(
                    f"{asset['number']} has never been assessed over"
                    f" section {section['code']}"
                )
        else:
            verdict = str(assessment["verdict"])
            cap = assessment["max_speed_kmh"]
            if verdict == "foul":
                worst = get_clearance(store, int(assessment["worst_clearance_id"]))
                reasons.append(
                    f"foul by {-int(assessment['worst_margin_mm'])}mm"
                    f" at {worst['name']} ({worst['code']}); prohibited"
                    f" over {section['code']}"
                )
            elif verdict == "unknown":
                reasons.append(
                    f"no current clearances surveyed on"
                    f" {section['code']}; clearance is unknown, not"
                    " clear"
                )
            elif verdict == "restricted":
                warnings.append(
                    f"restricted: worst margin"
                    f" {assessment['worst_margin_mm']}mm, at most"
                    f" {cap}km/h"
                )
            if int(assessment["stale_clearances"]):
                warnings.append(
                    f"{assessment['stale_clearances']} clearance"
                    " survey(s) were overdue at assessment"
                )
    restrictions = _active_restrictions(
        store, kind, int(asset["id"]), int(section["id"]), on
    )
    for restriction in restrictions:
        if restriction["kind"] == "prohibition":
            reasons.append(
                f"manual prohibition {restriction['code']}:" f" {restriction['reason']}"
            )
            cap = None
        else:
            warnings.append(
                f"manual restriction {restriction['code']}: at most"
                f" {restriction['max_speed_kmh']}km/h"
                f" ({restriction['reason']})"
            )
            if cap is not None:
                cap = min(cap, int(restriction["max_speed_kmh"]))
    asset_max = asset["max_speed_kmh"] if kind == "locomotive" else None
    max_speed: int | None = None
    if cap is not None and not reasons:
        max_speed = min(
            int(cap),
            int(section["speed_limit_kmh"]),
            int(asset_max) if asset_max is not None else int(cap),
        )
    overdue = [
        c
        for c in _section_clearances(store, section, current_only=True)
        if parse_stored_date(c["resurvey_due_on"]) < on
    ]
    if overdue:
        warnings.append(
            f"{len(overdue)} clearance survey(s) overdue re-survey"
            f" on {section['code']}:"
            f" {', '.join(str(c['code']) for c in overdue)}"
        )
    return {
        "asset_kind": kind,
        "asset": asset["number"],
        "section": section["code"],
        "on": on.isoformat(),
        "cleared": not reasons and max_speed is not None,
        "verdict": verdict,
        "max_speed_kmh": max_speed,
        "section_speed_limit_kmh": section["speed_limit_kmh"],
        "profile": profile["code"] if profile else None,
        "assessment": assessment["code"] if assessment else None,
        "worst_margin_mm": (assessment["worst_margin_mm"] if assessment else None),
        "manual_restrictions": [r["code"] for r in restrictions],
        "reasons": reasons,
        "warnings": warnings,
    }


def require_cleared(
    store: Store,
    *,
    section_ref: str | int,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    on: date | None = None,
    speed_kmh: int | None = None,
) -> dict[str, Any]:
    """``clearance_for``, raising ``FitnessError`` if not cleared."""
    answer = clearance_for(
        store,
        section_ref=section_ref,
        locomotive_ref=locomotive_ref,
        vehicle_ref=vehicle_ref,
        on=on,
    )
    if not answer["cleared"]:
        raise FitnessError(
            f"{answer['asset']} is not cleared over"
            f" {answer['section']}: {'; '.join(answer['reasons'])}"
        )
    if speed_kmh is not None and speed_kmh > int(answer["max_speed_kmh"]):
        raise FitnessError(
            f"{answer['asset']} is cleared over {answer['section']}"
            f" at {answer['max_speed_kmh']}km/h, not {speed_kmh}km/h"
        )
    return answer


def route_clearance(
    store: Store,
    *,
    from_station_ref: str | int,
    to_station_ref: str | int,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Clearance over every section between two stations.

    The route is only as clear as its worst section: one foul or
    unknown section blocks the route, and the route speed is the
    slowest section's answer.
    """
    on = on or date.today()
    start = get_station(store, from_station_ref)
    end = get_station(store, to_station_ref)
    if start["id"] == end["id"]:
        raise ValidationError("a route needs two different stations")
    sections = sections_between(store, int(start["id"]), int(end["id"]))
    if not sections:
        raise ValidationError(f"no sections join {start['code']} and {end['code']}")
    answers = [
        clearance_for(
            store,
            section_ref=int(section["id"]),
            locomotive_ref=locomotive_ref,
            vehicle_ref=vehicle_ref,
            on=on,
        )
        for section in sections
    ]
    blocked = [a for a in answers if not a["cleared"]]
    speeds = [int(a["max_speed_kmh"]) for a in answers if a["cleared"]]
    verdict = max(
        (str(a["verdict"]) for a in answers),
        key=lambda v: _VERDICT_RANK[v],
    )
    return {
        "asset_kind": answers[0]["asset_kind"],
        "asset": answers[0]["asset"],
        "from_station": start["code"],
        "to_station": end["code"],
        "on": on.isoformat(),
        "cleared": not blocked,
        "verdict": verdict,
        "max_speed_kmh": min(speeds) if speeds and not blocked else None,
        "sections": answers,
        "blocked_sections": [a["section"] for a in blocked],
        "reasons": [
            f"{a['section']}: {reason}" for a in blocked for reason in a["reasons"]
        ],
    }


def _finding_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    defect_status = None
    if row["defect_id"] is not None:
        defect_status = get_defect(store, int(row["defect_id"]))["status"]
    return {
        "id": row["id"],
        "code": row["code"],
        "run": get_run(store, int(row["run_id"]))["code"],
        "clearance": (
            str(get_clearance(store, int(row["clearance_id"]))["code"])
            if row["clearance_id"] is not None
            else None
        ),
        "kind": row["kind"],
        "severity": row["severity"],
        "margin_mm": row["margin_mm"],
        "foul": row["kind"] == "contact"
        or (row["margin_mm"] is not None and int(row["margin_mm"]) < 0),
        "description": row["description"],
        "found_at": row["found_at"],
        "found_by": _person_code(store, row["found_by_id"]),
        "status": row["status"],
        "resolved_at": row["resolved_at"],
        "resolved_by": _person_code(store, row["resolved_by_id"]),
        "resolution": row["resolution"] or None,
        "defect_id": row["defect_id"],
        "defect_status": defect_status,
    }


def _costs_summary(store: Store, run_id: int) -> dict[str, Any]:
    costs = _child_rows(store, "gauging_run_costs", "run_id", run_id, "id")
    by_kind = {
        kind: sum(int(c["amount_cents"]) for c in costs if c["kind"] == kind)
        for kind in COST_KINDS
    }
    total = sum(by_kind.values())
    return {
        "cost_rows": len(costs),
        "labour_cents": by_kind["labour"],
        "equipment_cents": by_kind["equipment"],
        "other_cents": by_kind["other"],
        "labour_minutes": sum(int(c["labour_minutes"] or 0) for c in costs),
        "equipment_days": sum(int(c["equipment_days"] or 0) for c in costs),
        "total_cents": total,
        "total": format_money(total),
    }


def _open_findings(
    store: Store, run_id: int, severities: tuple[str, ...]
) -> list[dict[str, Any]]:
    return [
        f
        for f in _child_rows(
            store, "gauging_run_findings", "run_id", run_id, "found_at, id"
        )
        if f["status"] == "open" and f["severity"] in severities
    ]


def _run_problems(store: Store, row: dict[str, Any], now: datetime) -> list[str]:
    problems: list[str] = []
    for finding in _open_findings(store, int(row["id"]), ("critical", "major")):
        problems.append(
            f"open {finding['severity']} finding {finding['code']}"
            f" ({finding['kind']}): {finding['description']}"
        )
    if (
        row["status"] == "planned"
        and parse_stored_date(row["planned_for"]) < now.date()
    ):
        problems.append(f"planned for {row['planned_for']} and still not run")
    if row["status"] == "running" and row["started_at"] is not None:
        hours = _minutes_between(row["started_at"], now) / 60
        if hours > 24:
            problems.append(
                f"running since {row['started_at']},"
                f" {hours:.0f} hours; a gauging run is a day's work"
            )
    if row["status"] == "completed":
        section = get_section(store, int(row["section_id"]))
        if int(row["distance_m"] or 0) < int(section["length_m"]):
            problems.append(
                f"completed over {row['distance_m']}m of section"
                f" {section['code']}'s {section['length_m']}m;"
                " the frame did not cover the section"
            )
        if _costs_summary(store, int(row["id"]))["cost_rows"] == 0:
            problems.append("completed with no costs recorded")
    return problems


def _run_view(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    kind, asset = _asset_of_row(store, row)
    section = get_section(store, int(row["section_id"]))
    duration = (
        _minutes_between(row["started_at"], row["finished_at"])
        if row["started_at"] and row["finished_at"]
        else None
    )
    problems = _run_problems(store, row, now)
    return {
        "id": row["id"],
        "code": row["code"],
        "section": section["code"],
        "asset_kind": kind,
        "asset": asset["number"],
        "profile": (
            str(get_profile(store, int(row["profile_id"]))["code"])
            if row["profile_id"] is not None
            else None
        ),
        "status": row["status"],
        "planned_for": row["planned_for"],
        "planned_at": row["planned_at"],
        "planned_by": _person_code(store, row["planned_by_id"]),
        "lead": _person_code(store, row["lead_id"]),
        "frame_half_width_mm": row["frame_half_width_mm"],
        "frame_height_mm": row["frame_height_mm"],
        "max_speed_kmh": row["max_speed_kmh"],
        "started_at": row["started_at"],
        "started_by": _person_code(store, row["started_by_id"]),
        "finished_at": row["finished_at"],
        "finished_by": _person_code(store, row["finished_by_id"]),
        "distance_m": row["distance_m"],
        "section_length_m": section["length_m"],
        "duration_minutes": duration,
        "abort_reason": row["abort_reason"] or None,
        "cancel_reason": row["cancel_reason"] or None,
        "notes": row["notes"] or None,
        "open_critical_findings": len(
            _open_findings(store, int(row["id"]), ("critical",))
        ),
        "open_major_findings": len(_open_findings(store, int(row["id"]), ("major",))),
        "costs": _costs_summary(store, int(row["id"])),
        "compliant": not problems,
        "problems": problems,
    }


def _log_run(
    store: Store,
    run_id: int,
    at: datetime,
    stage: str,
    summary: str,
    *,
    by_id: int | None = None,
) -> None:
    store.execute(
        "INSERT INTO gauging_run_stages (run_id, at, stage, summary,"
        " by_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (run_id, format_moment(at), stage, summary, by_id, now_iso()),
    )


def _finish_run(
    store: Store,
    actor: str,
    action: str,
    run_id: int,
    details: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    store.audit(actor, action, "gauging_run", run_id, details)
    return _run_view(store, get_run(store, run_id), now)


def plan_run(
    store: Store,
    actor: str | None,
    *,
    section_ref: str | int,
    planned_by_ref: str | int,
    lead_ref: str | int,
    planned_for: date,
    frame_half_width_mm: int,
    frame_height_mm: int,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    profile_ref: str | int | None = None,
    max_speed_kmh: int = 15,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Plan a physical gauging run over a section.

    The frame must be at least as wide and tall as the profile it
    proves -- a frame narrower than the envelope proves nothing --
    and one live run per section: two frames feeling for the same
    bridges on the same day help nobody.  A foul or unknown
    assessment is exactly when a run is wanted, so planning is
    never refused on the verdict; the frame is how the register
    learns.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(
        frame_half_width_mm, what="frame half-width mm", low=500, high=2500
    )
    require_int_range(frame_height_mm, what="frame height mm", low=2000, high=6000)
    require_int_range(
        max_speed_kmh, what="max speed km/h", low=5, high=MAX_RUN_SPEED_KMH
    )
    if planned_for < at.date():
        raise ValidationError(
            f"planned for {planned_for.isoformat()}, before today"
            f" {at.date().isoformat()}; a run is planned ahead"
        )
    with store.write():
        section = get_section(store, section_ref)
        if section["status"] == "closed":
            raise ConflictError(
                f"section {section['code']} is closed; the frame"
                " does not run over a closed section"
            )
        if max_speed_kmh > int(section["speed_limit_kmh"]):
            raise ValidationError(
                f"run speed {max_speed_kmh}km/h is over section"
                f" {section['code']}'s limit"
                f" {section['speed_limit_kmh']}km/h"
            )
        kind, asset = _asset(store, locomotive_ref, vehicle_ref)
        _require_not_withdrawn(kind, asset, "run under a gauging frame")
        planner = get_person(store, planned_by_ref)
        _require_active(planner, "planning a gauging run")
        lead = get_person(store, lead_ref)
        _require_active(lead, "leading a gauging run")
        profile_id = None
        if profile_ref is not None:
            profile = get_profile(store, profile_ref)
            if profile["status"] != "active":
                raise ConflictError(
                    f"{profile['code']} is {profile['status']}; a run"
                    " proves an approved profile"
                )
            profile_kind, profile_asset = _asset_of_row(store, profile)
            if profile_kind != kind or profile_asset["id"] != asset["id"]:
                raise ValidationError(
                    f"profile {profile['code']} is for"
                    f" {profile_asset['number']}, not {asset['number']}"
                )
            points = _profile_points(store, int(profile["id"]))
            dynamic = max(w for _, w in points) + int(profile["sway_mm"])
            if frame_half_width_mm < dynamic:
                raise ConflictError(
                    f"frame half-width {frame_half_width_mm}mm is"
                    f" narrower than {profile['code']}'s dynamic"
                    f" envelope {dynamic}mm; it would prove nothing"
                )
            top = points[-1][0] + int(profile["bounce_mm"])
            if frame_height_mm < top:
                raise ConflictError(
                    f"frame height {frame_height_mm}mm is below"
                    f" {profile['code']}'s top {top}mm with bounce"
                )
            profile_id = int(profile["id"])
        live = store.one(
            "SELECT * FROM gauging_runs WHERE section_id = ?"
            " AND status IN ('planned', 'running') ORDER BY id",
            (section["id"],),
        )
        if live is not None:
            raise ConflictError(
                f"section {section['code']} already has live gauging"
                f" run {live['code']} ({live['status']})"
            )
        loco_id, vehicle_id = _asset_columns(kind, int(asset["id"]))
        code = next_code(store, "gauging_runs", "GRN")
        try:
            run_id = store.execute(
                "INSERT INTO gauging_runs (code, section_id,"
                " locomotive_id, vehicle_id, profile_id, status,"
                " planned_for, planned_at, planned_by_id, lead_id,"
                " frame_half_width_mm, frame_height_mm,"
                " max_speed_kmh, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, 'planned', ?, ?, ?, ?, ?, ?,"
                " ?, ?, ?)",
                (
                    code,
                    section["id"],
                    loco_id,
                    vehicle_id,
                    profile_id,
                    planned_for.isoformat(),
                    format_moment(at),
                    planner["id"],
                    lead["id"],
                    frame_half_width_mm,
                    frame_height_mm,
                    max_speed_kmh,
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ConflictError(
                f"section {section['code']} already has a live" " gauging run"
            ) from exc
        _log_run(
            store,
            run_id,
            at,
            "planned",
            f"Gauging run planned for {planned_for.isoformat()} over"
            f" {section['code']}, lead {lead['code']}, frame"
            f" {frame_half_width_mm}mm half-width at"
            f" {max_speed_kmh}km/h",
            by_id=int(planner["id"]),
        )
        return _finish_run(
            store,
            actor,
            "gauging.run_plan",
            run_id,
            {"code": code, "section": section["code"]},
            at,
        )


def cancel_run(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Stand a planned run down; a running frame is aborted, not cancelled."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="cancellation reason")
    with store.write():
        row = get_run(store, ref)
        check_transition("gauging run", row["status"], "cancelled", RUN_STATUSES)
        if at < _moment(row["planned_at"]):
            raise ValidationError(
                f"cancellation at {format_moment(at)} is before the"
                f" run was planned {row['planned_at']}"
            )
        store.execute(
            "UPDATE gauging_runs SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        _log_run(store, int(row["id"]), at, "cancelled", f"Cancelled: {reason}")
        return _finish_run(
            store,
            actor,
            "gauging.run_cancel",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
            at,
        )


def start_run(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Start the run; the lead drives it, ticket in date."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_run(store, ref)
        check_transition("gauging run", row["status"], "running", RUN_STATUSES)
        by = get_person(store, by_ref)
        require_competency(store, by, "driver", at.date())
        if at.date() < parse_stored_date(row["planned_for"]):
            raise ConflictError(
                f"{row['code']} is planned for {row['planned_for']};"
                f" starting on {at.date().isoformat()} is ahead of"
                " the plan and its possession"
            )
        section = get_section(store, int(row["section_id"]))
        if section["status"] == "closed":
            raise ConflictError(
                f"section {section['code']} is closed; the frame" " does not run"
            )
        kind, asset = _asset_of_row(store, row)
        _require_not_withdrawn(kind, asset, "run under a gauging frame")
        store.execute(
            "UPDATE gauging_runs SET status = 'running',"
            " started_at = ?, started_by_id = ? WHERE id = ?",
            (format_moment(at), by["id"], row["id"]),
        )
        _log_run(
            store,
            int(row["id"]),
            at,
            "started",
            f"Frame on the move over {section['code']}," f" driven by {by['code']}",
            by_id=int(by["id"]),
        )
        return _finish_run(
            store,
            actor,
            "gauging.run_start",
            int(row["id"]),
            {"code": row["code"], "by": by["code"]},
            at,
        )


def _finish_run_movement(
    store: Store,
    actor: str,
    row: dict[str, Any],
    target: str,
    *,
    by: dict[str, Any],
    at: datetime,
    distance_m: int | None,
    reason: str,
) -> dict[str, Any]:
    check_transition("gauging run", row["status"], target, RUN_STATUSES)
    if at < _moment(row["started_at"]):
        raise ValidationError(
            f"{target} at {format_moment(at)} is before the run"
            f" started {row['started_at']}"
        )
    store.execute(
        "UPDATE gauging_runs SET status = ?, finished_at = ?,"
        " finished_by_id = ?, distance_m = ?, abort_reason = ?"
        " WHERE id = ?",
        (
            target,
            format_moment(at),
            by["id"],
            distance_m,
            reason if target == "aborted" else "",
            row["id"],
        ),
    )
    summary = (
        f"Run completed over {distance_m}m by {by['code']}"
        if target == "completed"
        else f"Run aborted by {by['code']}: {reason}"
    )
    _log_run(store, int(row["id"]), at, target, summary, by_id=int(by["id"]))
    return _finish_run(
        store,
        actor,
        f"gauging.run_{target}",
        int(row["id"]),
        {"code": row["code"], "by": by["code"]},
        at,
    )


def complete_run(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    distance_m: int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Complete the run as a proof of the section.

    Refused over open critical or major findings -- a frame that
    struck something has not proved the section -- and the frame
    must have covered the section's length, or the far end is
    unproved however clean the near end was.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(distance_m, what="distance m", low=0, high=10_000_000)
    with store.write():
        row = get_run(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "completing a gauging run")
        blocking = _open_findings(store, int(row["id"]), ("critical", "major"))
        if blocking:
            codes = ", ".join(f"{f['code']} ({f['severity']})" for f in blocking)
            raise ConflictError(
                f"{row['code']} has open findings ({codes}); the"
                " section is not proved over them -- resolve them"
                " or abort the run"
            )
        section = get_section(store, int(row["section_id"]))
        if distance_m < int(section["length_m"]):
            raise ConflictError(
                f"frame covered {distance_m}m of section"
                f" {section['code']}'s {section['length_m']}m; a"
                " part-run proves part of a section"
            )
        return _finish_run_movement(
            store,
            actor,
            row,
            "completed",
            by=by,
            at=at,
            distance_m=distance_m,
            reason="",
        )


def abort_run(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    by_ref: str | int,
    reason: str,
    distance_m: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Abort a running frame; the reason is part of the record."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="abort reason", max_len=300)
    if distance_m is not None:
        require_int_range(distance_m, what="distance m", low=0, high=10_000_000)
    with store.write():
        row = get_run(store, ref)
        by = get_person(store, by_ref)
        _require_active(by, "aborting a gauging run")
        return _finish_run_movement(
            store,
            actor,
            row,
            "aborted",
            by=by,
            at=at,
            distance_m=distance_m,
            reason=reason,
        )


def _severity_floor(kind: str, margin_mm: int | None) -> str:
    """Severity a finding cannot be talked below, whatever is claimed."""
    if kind == "contact" or (margin_mm is not None and margin_mm < 0):
        return "critical"
    if kind == "near_miss" or (margin_mm is not None and margin_mm < 25):
        return "major"
    return "minor"


def record_finding(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    severity: str,
    description: str,
    found_by_ref: str | int,
    clearance_ref: str | int | None = None,
    margin_mm: int | None = None,
    raise_defect: bool = False,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record what the frame found, while the run is running.

    Contact and negative margins are foul: severity is floored at
    critical, a safety defect is raised against the run's asset at
    once, and a linked clearance survey is invalidated -- it said
    the frame would fit, and the frame says otherwise -- staling
    the section's assessments in the same transaction.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, FINDING_KINDS, "finding kind")
    severity = require_choice(severity, SEVERITIES, "severity")
    description = require_text(description, what="finding description", max_len=500)
    if margin_mm is not None:
        require_int_range(margin_mm, what="margin mm", low=-2000, high=5000)
    if kind == "contact" and margin_mm is None:
        margin_mm = 0
    if kind == "contact" and margin_mm is not None and margin_mm > 0:
        raise ValidationError(
            f"contact with a positive margin ({margin_mm}mm) is a"
            " near miss, not contact"
        )
    floor = _severity_floor(kind, margin_mm)
    if _SEVERITY_RANK[severity] < _SEVERITY_RANK[floor]:
        severity = floor
    foul = kind == "contact" or (margin_mm is not None and margin_mm < 0)
    with store.write():
        row = get_run(store, ref)
        if row["status"] != "running":
            raise ConflictError(
                f"{row['code']} is {row['status']}; findings are"
                " recorded while the frame is on the move"
            )
        if at < _moment(row["started_at"]):
            raise ValidationError(
                f"finding at {format_moment(at)} is before the run"
                f" started {row['started_at']}"
            )
        finder = get_person(store, found_by_ref)
        _require_active(finder, "recording findings")
        clearance = None
        if clearance_ref is not None:
            clearance = get_clearance(store, clearance_ref)
            section = get_section(store, int(row["section_id"]))
            places = {int(c["id"]) for c in _section_clearances(store, section)}
            if int(clearance["id"]) not in places:
                raise ValidationError(
                    f"clearance {clearance['code']} does not stand on"
                    f" section {section['code']} or at its stations"
                )
        code = next_code(store, "gauging_run_findings", "GFD")
        defect_id = None
        if severity == "critical" or raise_defect:
            asset_kind, asset = _asset_of_row(store, row)
            defect = report_defect(
                store,
                actor,
                title=(
                    f"Gauging finding {code} ({kind}) on"
                    f" {asset['number']}: {description}"
                )[:200],
                severity={
                    "critical": "safety",
                    "major": "major",
                    "minor": "minor",
                }[severity],
                locomotive=(int(asset["id"]) if asset_kind == "locomotive" else None),
                vehicle=(int(asset["id"]) if asset_kind == "vehicle" else None),
                reported_on=at.date(),
            )
            defect_id = int(defect["id"])
        finding_id = store.execute(
            "INSERT INTO gauging_run_findings (code, run_id,"
            " clearance_id, kind, severity, margin_mm, description,"
            " found_at, found_by_id, status, defect_id, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)",
            (
                code,
                row["id"],
                clearance["id"] if clearance else None,
                kind,
                severity,
                margin_mm,
                description,
                format_moment(at),
                finder["id"],
                defect_id,
                now_iso(),
            ),
        )
        invalidated = None
        staled = 0
        if foul and clearance is not None and clearance["status"] == "current":
            store.execute(
                "UPDATE gauging_clearances SET status = 'invalidated',"
                " invalidated_at = ?, invalidate_reason = ?"
                " WHERE id = ?",
                (
                    format_moment(at),
                    f"struck by gauging frame on run {row['code']}"
                    f" (finding {code})",
                    clearance["id"],
                ),
            )
            invalidated = clearance["code"]
            staled = _stale_for_clearance_place(
                store,
                section_id=clearance["section_id"],
                station_id=clearance["station_id"],
                reason=(
                    f"clearance {clearance['code']} struck on run" f" {row['code']}"
                ),
            )
        _log_run(
            store,
            int(row["id"]),
            at,
            "finding",
            f"{severity} finding {code} ({kind}): {description}",
            by_id=int(finder["id"]),
        )
        view = _finish_run(
            store,
            actor,
            "gauging.finding",
            int(row["id"]),
            {"code": row["code"], "finding": code, "severity": severity},
            at,
        )
        view["finding"] = _finding_view(store, get_finding(store, finding_id))
        view["invalidated_clearance"] = invalidated
        view["assessments_staled"] = staled
        return view


def resolve_finding(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    resolution: str,
    resolved_by_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Close a finding; a linked defect must be resolved first."""
    actor = require_actor(actor)
    at = _now(at)
    resolution = require_text(resolution, what="resolution", max_len=500)
    with store.write():
        finding = get_finding(store, ref)
        if finding["status"] != "open":
            raise ConflictError(
                f"finding {finding['code']} is already" f" {finding['status']}"
            )
        run = get_run(store, int(finding["run_id"]))
        if run["status"] not in RUN_LIVE:
            raise ConflictError(
                f"{run['code']} is {run['status']}; its findings are"
                " settled while the run is live"
            )
        if at < _moment(finding["found_at"]):
            raise ValidationError(
                f"resolution at {format_moment(at)} is before the"
                f" finding {finding['found_at']}"
            )
        resolver = get_person(store, resolved_by_ref)
        _require_active(resolver, "resolving findings")
        if finding["defect_id"] is not None:
            defect = get_defect(store, int(finding["defect_id"]))
            if defect["status"] != "resolved":
                raise ConflictError(
                    f"finding {finding['code']} raised defect"
                    f" #{defect['id']}, still {defect['status']};"
                    " resolve the defect, then the finding"
                )
        store.execute(
            "UPDATE gauging_run_findings SET status = 'resolved',"
            " resolved_at = ?, resolved_by_id = ?, resolution = ?"
            " WHERE id = ?",
            (format_moment(at), resolver["id"], resolution, finding["id"]),
        )
        _log_run(
            store,
            int(run["id"]),
            at,
            "finding_resolved",
            f"Finding {finding['code']} resolved: {resolution}",
            by_id=int(resolver["id"]),
        )
        view = _finish_run(
            store,
            actor,
            "gauging.finding_resolved",
            int(run["id"]),
            {"code": run["code"], "finding": finding["code"]},
            at,
        )
        view["finding"] = _finding_view(store, get_finding(store, int(finding["id"])))
        return view


def _round_half_up(numerator: int, denominator: int) -> int:
    return (2 * numerator + denominator) // (2 * denominator)


def record_cost(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    amount_cents: int | None = None,
    labour_minutes: int | None = None,
    rate_cents_per_hour: int | None = None,
    equipment_days: int | None = None,
    price_cents_per_day: int | None = None,
    incurred_on: date | None = None,
    reference: str = "",
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """A run cost; measured kinds derive their amount, exactly.

    Labour is minutes at an hourly rate and equipment hire is
    days at a daily price, each rounded half-up to whole cents
    once.  A stated amount that disagrees with the arithmetic is
    refused, not filed.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, COST_KINDS, "cost kind")
    fields = {
        "labour": (labour_minutes, rate_cents_per_hour),
        "equipment": (equipment_days, price_cents_per_day),
    }
    for other_kind, (quantity, price) in fields.items():
        if other_kind != kind and (quantity is not None or price is not None):
            raise ValidationError(
                f"{other_kind} quantity/price does not belong on a" f" {kind} cost"
            )
    if kind == "labour":
        if labour_minutes is None or rate_cents_per_hour is None:
            raise ValidationError("a labour cost needs minutes and a rate")
        require_int_range(labour_minutes, what="labour minutes", low=1, high=100_000)
        require_int_range(
            rate_cents_per_hour, what="rate cents per hour", low=0, high=1_000_000
        )
        derived = _round_half_up(labour_minutes * rate_cents_per_hour, 60)
    elif kind == "equipment":
        if equipment_days is None or price_cents_per_day is None:
            raise ValidationError("an equipment cost needs days and a price per day")
        require_int_range(equipment_days, what="equipment days", low=1, high=365)
        require_int_range(
            price_cents_per_day, what="price cents per day", low=0, high=10_000_000
        )
        derived = equipment_days * price_cents_per_day
    else:
        if amount_cents is None:
            raise ValidationError("an other cost needs its amount")
        derived = amount_cents
    require_int_range(derived, what="amount cents", low=0, high=100_000_000)
    if amount_cents is not None and kind != "other" and amount_cents != derived:
        raise ValidationError(
            f"stated amount {format_money(amount_cents)} disagrees"
            f" with the arithmetic {format_money(derived)}"
        )
    with store.write():
        row = get_run(store, ref)
        if row["status"] == "cancelled":
            raise ConflictError(
                f"{row['code']} is cancelled; its costs are not"
                " recorded against a run that never happened"
            )
        incurred = incurred_on or at.date()
        store.execute(
            "INSERT INTO gauging_run_costs (run_id, kind,"
            " amount_cents, labour_minutes, rate_cents_per_hour,"
            " equipment_days, price_cents_per_day, incurred_on,"
            " reference, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                kind,
                derived,
                labour_minutes,
                rate_cents_per_hour,
                equipment_days,
                price_cents_per_day,
                incurred.isoformat(),
                reference.strip(),
                notes.strip(),
                now_iso(),
            ),
        )
        _log_run(
            store,
            int(row["id"]),
            at,
            "cost",
            f"{kind} cost {format_money(derived)}",
        )
        return _finish_run(
            store,
            actor,
            "gauging.cost",
            int(row["id"]),
            {"code": row["code"], "kind": kind, "amount_cents": derived},
            at,
        )


def log_note(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    summary: str,
    by_ref: str | int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A free note on the run sheet; stage entries cannot be forged."""
    actor = require_actor(actor)
    at = _now(at)
    summary = require_text(summary, what="note summary", max_len=500)
    with store.write():
        row = get_run(store, ref)
        if at < _moment(row["planned_at"]):
            raise ValidationError(
                f"note at {format_moment(at)} is before the run was"
                f" planned {row['planned_at']}"
            )
        by_id = None
        if by_ref is not None:
            by_id = int(get_person(store, by_ref)["id"])
        _log_run(store, int(row["id"]), at, "note", summary, by_id=by_id)
        return _finish_run(
            store,
            actor,
            "gauging.note",
            int(row["id"]),
            {"code": row["code"]},
            at,
        )


def list_runs(
    store: Store,
    *,
    status: str | None = None,
    section_ref: str | int | None = None,
    on: date | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    now = _now(now)
    if status is not None:
        require_choice(status, tuple(RUN_STATUSES), "run status")
    sql = "SELECT * FROM gauging_runs WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if on is not None:
        sql += " AND planned_for = ?"
        params.append(on.isoformat())
    sql += " ORDER BY planned_for, planned_at, id"
    return [_run_view(store, r, now) for r in store.all(sql, tuple(params))]


def show_run(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_run(store, ref)
    view = _run_view(store, row, now)
    run_id = int(row["id"])
    view["stages"] = [
        {
            "at": s["at"],
            "stage": s["stage"],
            "summary": s["summary"],
            "by": _person_code(store, s["by_id"]),
            "elapsed_minutes": _minutes_between(row["planned_at"], s["at"]),
        }
        for s in _child_rows(store, "gauging_run_stages", "run_id", run_id, "at, id")
    ]
    view["findings"] = [
        _finding_view(store, f)
        for f in _child_rows(
            store, "gauging_run_findings", "run_id", run_id, "found_at, id"
        )
    ]
    view["cost_rows"] = [
        {
            "kind": c["kind"],
            "amount_cents": c["amount_cents"],
            "amount": format_money(int(c["amount_cents"])),
            "labour_minutes": c["labour_minutes"],
            "rate_cents_per_hour": c["rate_cents_per_hour"],
            "equipment_days": c["equipment_days"],
            "price_cents_per_day": c["price_cents_per_day"],
            "incurred_on": c["incurred_on"],
            "reference": c["reference"] or None,
            "notes": c["notes"] or None,
        }
        for c in _child_rows(store, "gauging_run_costs", "run_id", run_id, "id")
    ]
    return view


def compliance(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_run(store, ref)
    problems = _run_problems(store, row, now)
    return {
        "code": row["code"],
        "section": get_section(store, int(row["section_id"]))["code"],
        "status": row["status"],
        "at": format_moment(now),
        "compliant": not problems,
        "problems": problems,
        "open_critical_findings": len(
            _open_findings(store, int(row["id"]), ("critical",))
        ),
        "open_major_findings": len(_open_findings(store, int(row["id"]), ("major",))),
        "costs_recorded": _costs_summary(store, int(row["id"]))["cost_rows"] > 0,
    }


def costs_summary(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_run(store, ref)
    summary = _costs_summary(store, int(row["id"]))
    summary.update(
        {
            "code": row["code"],
            "section": get_section(store, int(row["section_id"]))["code"],
            "status": row["status"],
            "at": format_moment(now),
        }
    )
    return summary


def due_list(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """The gauging engineer's list: surveys owed and stale verdicts."""
    on = on or date.today()
    clearances = store.all(
        "SELECT * FROM gauging_clearances WHERE status = 'current'"
        " ORDER BY resurvey_due_on, code"
    )
    overdue = [
        _clearance_view(store, r, on)
        for r in clearances
        if parse_stored_date(r["resurvey_due_on"]) < on
    ]
    due_soon = [
        _clearance_view(store, r, on)
        for r in clearances
        if on
        <= parse_stored_date(r["resurvey_due_on"])
        <= on + timedelta(days=SURVEY_WARN_DAYS)
    ]
    invalidated = [
        _clearance_view(store, r, on)
        for r in store.all(
            "SELECT * FROM gauging_clearances"
            " WHERE status = 'invalidated' ORDER BY invalidated_at, code"
        )
    ]
    stale = [
        _assessment_view(store, r)
        for r in store.all(
            "SELECT * FROM gauging_assessments WHERE status = 'stale'"
            " ORDER BY assessed_at, id"
        )
    ]
    sections = store.all("SELECT * FROM sections ORDER BY code")
    unsurveyed = [
        str(s["code"])
        for s in sections
        if not _section_clearances(store, s, current_only=True)
    ]
    return {
        "on": on.isoformat(),
        "current_clearances": len(clearances),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "due_soon": due_soon,
        "due_soon_count": len(due_soon),
        "invalidated": invalidated,
        "invalidated_count": len(invalidated),
        "stale_assessments": stale,
        "stale_assessment_count": len(stale),
        "unsurveyed_sections": unsurveyed,
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Register summary: profiles, verdicts, runs, findings, costs."""
    on = on or date.today()
    now = datetime.combine(on, datetime.min.time())
    profiles = store.all("SELECT * FROM gauging_profiles ORDER BY code")
    assessments = store.all(
        "SELECT * FROM gauging_assessments ORDER BY assessed_at, id"
    )
    current = [a for a in assessments if a["status"] == "current"]
    by_verdict = {
        verdict: sum(1 for a in current if a["verdict"] == verdict)
        for verdict in VERDICTS
    }
    runs = store.all("SELECT * FROM gauging_runs ORDER BY planned_at, id")
    run_views = [_run_view(store, r, now) for r in runs]
    by_status: dict[str, int] = {}
    for view in run_views:
        by_status[str(view["status"])] = by_status.get(str(view["status"]), 0) + 1
    findings = store.all("SELECT * FROM gauging_run_findings ORDER BY id")
    cost_totals = {kind: 0 for kind in COST_KINDS}
    for row in runs:
        summary = _costs_summary(store, int(row["id"]))
        for kind in COST_KINDS:
            cost_totals[kind] += int(summary[f"{kind}_cents"])
    total_cents = sum(cost_totals.values())
    due = due_list(store, on=on)
    restrictions = store.all(
        "SELECT * FROM gauging_restrictions WHERE status = 'active'"
        " AND (expires_on IS NULL OR expires_on >= ?)",
        (on.isoformat(),),
    )
    tightest = min(
        (a for a in current if a["worst_margin_mm"] is not None),
        key=lambda a: int(a["worst_margin_mm"]),
        default=None,
    )
    return {
        "on": on.isoformat(),
        "profiles": len(profiles),
        "active_profiles": sum(1 for p in profiles if p["status"] == "active"),
        "draft_profiles": sum(1 for p in profiles if p["status"] == "draft"),
        "current_clearances": due["current_clearances"],
        "overdue_surveys": due["overdue_count"],
        "invalidated_clearances": due["invalidated_count"],
        "unsurveyed_sections": due["unsurveyed_sections"],
        "current_assessments": len(current),
        "assessments_by_verdict": by_verdict,
        "stale_assessments": due["stale_assessment_count"],
        "tightest_margin_mm": (tightest["worst_margin_mm"] if tightest else None),
        "tightest_assessment": tightest["code"] if tightest else None,
        "active_restrictions": len(restrictions),
        "runs": len(run_views),
        "live_runs": sum(1 for v in run_views if v["status"] in RUN_LIVE),
        "runs_by_status": by_status,
        "findings": len(findings),
        "open_critical_findings": sum(
            1 for f in findings if f["status"] == "open" and f["severity"] == "critical"
        ),
        "open_major_findings": sum(
            1 for f in findings if f["status"] == "open" and f["severity"] == "major"
        ),
        "costs_by_kind_cents": cost_totals,
        "cost_total_cents": total_cents,
        "cost_total": format_money(total_cents),
        "due": due,
    }
