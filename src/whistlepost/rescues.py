"""Failed-train rescues: getting a dead train off a single line.

A rescue starts when a timetabled service fails inside a section:
the incident records where (section and chainage), why, and how many
passengers are aboard, vulnerable ones counted separately.  The
failed train's weight and braked weight are snapshotted from its
formation at report time, because the formation may be disbanded
while the rescue is still being argued about; a failed locomotive's
own brakes are treated as isolated, so only the vehicles' braked
weight counts.  One live rescue per service, per section and per
rescue locomotive -- the section is occupied, and nobody else may
plan around it.

The lifecycle is reported -> assessed -> dispatched -> coupled ->
hauled_clear -> line_reopened -> closed, with cancellation only
before dispatch (a false alarm, or the train recovering under its
own power).  Assessment names the station the dead train will be
hauled clear to.  Before a rescue locomotive may enter the occupied
section the signalman issues a token, pilotman or block authority
with an expiry; an expired authority blocks dispatch, coupling and
hauling alike, and renewal supersedes the old authority rather than
editing it.  Dispatch checks the rescue engine is fit, free of
blocking defects, not the failed engine, and strong enough: its
trailing limit, reduced on a steep gradient, must cover the whole
dead train, and the combined braked-weight ratio must stay at or
above half.  The driver needs route knowledge of the section, and
a steam rescue engine needs a fireman.

Passengers are reconciled, never just counted: aboard always equals
detrained plus remaining, vulnerable passengers reconcile on their
own line, onward transport may only carry people who have actually
detrained, and a welfare check whose headcount disagrees with the
reconciliation is refused as a discrepancy to resolve, not filed.
Welfare checks are due every forty-five minutes while anyone waits
aboard.  Knock-on cancellations flip the affected service to
cancelled and carry a refund-liability estimate.  Closing requires
nobody left aboard, the line reopened, the authority surrendered,
onward transport finished and costs recorded; settlement then adds
coal, crew, compensation vouchers, infrastructure and other costs
to the onward-transport bill and the refund liability.

Moments are naive local datetimes stored as ISO text to the minute,
so elapsed times, authority expiry and welfare overdue checks are
exact.  Money is integer cents.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from . import identifiers
from .crew import get_person, require_competency
from .errors import ConflictError, FitnessError, ValidationError
from .line import get_section, get_station, sections_between
from .mutations import check_transition, require_actor
from .stock import get_locomotive, locomotive_fitness, open_blocking_defects
from .store import Store, get_record, next_code, now_iso
from .trains import (
    formation_vehicles,
    get_formation,
    get_service,
    set_service_status,
)
from .values import (
    format_money,
    format_tonnes,
    require_choice,
    require_int_range,
    require_text,
)

CAUSES = (
    "loco_failure",
    "vehicle_failure",
    "derailment",
    "obstruction",
    "medical",
)
RESCUE_STATUSES: dict[str, tuple[str, ...]] = {
    "reported": ("assessed", "cancelled"),
    "assessed": ("dispatched", "cancelled"),
    "dispatched": ("coupled",),
    "coupled": ("hauled_clear",),
    "hauled_clear": ("line_reopened",),
    "line_reopened": ("closed",),
    "closed": (),
    "cancelled": (),
}
RESCUE_LIVE = (
    "reported",
    "assessed",
    "dispatched",
    "coupled",
    "hauled_clear",
    "line_reopened",
)
AUTHORITY_TYPES = ("token", "pilotman", "block")
AUTHORITY_STATUSES = ("active", "surrendered", "superseded")
DETRAIN_METHODS = ("platform", "lineside", "ramp", "ladder", "transfer_train")
TRANSPORT_KINDS = ("bus", "minibus", "taxi", "ambulance")
TRANSPORT_CAPACITY_CAPS = {"bus": 70, "minibus": 16, "taxi": 8, "ambulance": 4}
TRANSPORT_STATUSES: dict[str, tuple[str, ...]] = {
    "booked": ("arrived", "cancelled"),
    "arrived": ("departed", "cancelled"),
    "departed": ("completed",),
    "completed": (),
    "cancelled": (),
}
COST_KINDS = ("coal", "crew", "compensation_vouchers", "infrastructure", "other")
TIMELINE_KINDS = (
    "reported",
    "assessed",
    "authority_issued",
    "authority_surrendered",
    "dispatched",
    "coupled",
    "hauled_clear",
    "line_reopened",
    "detrainment",
    "welfare_check",
    "transport_booked",
    "transport_update",
    "cancellation",
    "cost",
    "announcement",
    "emergency_services",
    "inspection",
    "note",
    "closed",
    "cancelled",
)
# Timeline kinds a human may log by hand; the rest are written by the
# transitions themselves and cannot be forged through the log command.
LOGGABLE_KINDS = ("announcement", "emergency_services", "inspection", "note")
ASSESSOR_ROLES = ("station_master", "guard")
WELFARE_INTERVAL_MINUTES = 45
MIN_BRAKED_RATIO = 0.5
STEEP_GRADIENT_DENOMINATOR = 50
DEFAULT_REFUND_CENTS_PER_PASSENGER = 1500
_BRAKE_FACTOR = {"vacuum": 1.0, "air": 1.0, "hand": 0.5, "none": 0.0}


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


def get_rescue(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "rescues", ref, "rescue")


def get_transport(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "rescue_transport", ref, "rescue transport")


def _rows(store: Store, table: str, rescue_id: int, order: str) -> list[dict[str, Any]]:
    # Table and order come only from closed literals at the call sites;
    # the allowlist check fails loudly if that ever stops being true.
    safe_table = identifiers.table(table)
    safe_order = ", ".join(identifiers.column(c.strip()) for c in order.split(","))
    return store.all(
        f"SELECT * FROM {safe_table} WHERE rescue_id = ? ORDER BY {safe_order}",  # noqa: S608
        (rescue_id,),
    )


def _authorities(store: Store, rescue_id: int) -> list[dict[str, Any]]:
    return _rows(store, "rescue_authorities", rescue_id, "id")


def _active_authority(store: Store, rescue_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM rescue_authorities WHERE rescue_id = ?" " AND status = 'active'",
        (rescue_id,),
    )


def _detrainments(store: Store, rescue_id: int) -> list[dict[str, Any]]:
    return _rows(store, "rescue_detrainments", rescue_id, "at, id")


def _welfare_checks(store: Store, rescue_id: int) -> list[dict[str, Any]]:
    return _rows(store, "rescue_welfare_checks", rescue_id, "at, id")


def _transport_rows(store: Store, rescue_id: int) -> list[dict[str, Any]]:
    return _rows(store, "rescue_transport", rescue_id, "id")


def _cancellation_rows(store: Store, rescue_id: int) -> list[dict[str, Any]]:
    return _rows(store, "rescue_cancellations", rescue_id, "id")


def _cost_rows(store: Store, rescue_id: int) -> list[dict[str, Any]]:
    return _rows(store, "rescue_costs", rescue_id, "id")


def _timeline_rows(store: Store, rescue_id: int) -> list[dict[str, Any]]:
    return _rows(store, "rescue_timeline", rescue_id, "at, id")


def _passengers(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    """The reconciliation: aboard = detrained + remaining, always."""
    detrainments = _detrainments(store, int(row["id"]))
    detrained = sum(int(d["passenger_count"]) for d in detrainments)
    vulnerable_detrained = sum(int(d["vulnerable_count"]) for d in detrainments)
    carried = sum(
        int(t["passengers_carried"])
        for t in _transport_rows(store, int(row["id"]))
        if t["status"] in ("departed", "completed")
    )
    aboard = int(row["passengers_aboard"])
    vulnerable = int(row["vulnerable_aboard"])
    return {
        "aboard": aboard,
        "vulnerable_aboard": vulnerable,
        "detrained": detrained,
        "vulnerable_detrained": vulnerable_detrained,
        "remaining": aboard - detrained,
        "vulnerable_remaining": vulnerable - vulnerable_detrained,
        "carried_onward": carried,
        "awaiting_onward": detrained - carried,
        "balanced": aboard == detrained + (aboard - detrained) and carried <= detrained,
    }


def _settlement(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    costs = _cost_rows(store, int(row["id"]))
    by_kind = {
        kind: sum(int(c["amount_cents"]) for c in costs if c["kind"] == kind)
        for kind in COST_KINDS
    }
    transport_cents = sum(
        int(t["cost_cents"])
        for t in _transport_rows(store, int(row["id"]))
        if t["status"] != "cancelled"
    )
    refund_cents = sum(
        int(c["refund_liability_cents"])
        for c in _cancellation_rows(store, int(row["id"]))
    )
    vouchers = sum(int(c["vouchers_issued"] or 0) for c in costs)
    total = sum(by_kind.values()) + transport_cents + refund_cents
    return {
        "cost_rows": len(costs),
        "coal_cents": by_kind["coal"],
        "crew_cents": by_kind["crew"],
        "compensation_vouchers_cents": by_kind["compensation_vouchers"],
        "infrastructure_cents": by_kind["infrastructure"],
        "other_cents": by_kind["other"],
        "onward_transport_cents": transport_cents,
        "refund_liability_cents": refund_cents,
        "vouchers_issued": vouchers,
        "total_cents": total,
        "total": format_money(total),
    }


def _welfare_state(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    passengers = _passengers(store, row)
    checks = _welfare_checks(store, int(row["id"]))
    last_at = checks[-1]["at"] if checks else None
    waiting = passengers["remaining"] > 0 and row["status"] in RESCUE_LIVE
    since = last_at or row["reported_at"]
    minutes_since = _minutes_between(since, now)
    return {
        "checks": len(checks),
        "last_check_at": last_at,
        "interval_minutes": WELFARE_INTERVAL_MINUTES,
        "minutes_since_check": minutes_since if waiting else None,
        "overdue": bool(waiting and minutes_since > WELFARE_INTERVAL_MINUTES),
        "medical_needed": bool(checks and checks[-1]["medical_needed"]),
    }


def _authority_view(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    return {
        "code": row["code"],
        "authority_type": row["authority_type"],
        "section": get_section(store, int(row["section_id"]))["code"],
        "issued_by": get_person(store, int(row["issued_by_id"]))["code"],
        "issued_at": row["issued_at"],
        "expires_at": row["expires_at"],
        "surrendered_at": row["surrendered_at"],
        "status": row["status"],
        "expired": row["status"] == "active" and _moment(row["expires_at"]) <= now,
        "minutes_to_expiry": (
            _minutes_between(now, row["expires_at"])
            if row["status"] == "active"
            else None
        ),
        "notes": row["notes"] or None,
    }


def _person_code(store: Store, person_id: Any) -> str | None:
    if person_id is None:
        return None
    return str(get_person(store, int(person_id))["code"])


def _station_code(store: Store, station_id: Any) -> str | None:
    if station_id is None:
        return None
    return str(get_station(store, int(station_id))["code"])


def _loco_number(store: Store, loco_id: Any) -> str | None:
    if loco_id is None:
        return None
    return str(get_locomotive(store, int(loco_id))["number"])


def _failed_loco_id(store: Store, row: dict[str, Any]) -> int:
    service = get_service(store, int(row["service_id"]))
    formation = get_formation(store, int(service["formation_id"]))
    return int(formation["locomotive_id"])


def _compliance(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    passengers = _passengers(store, row)
    welfare = _welfare_state(store, row, now)
    authority = _active_authority(store, int(row["id"]))
    settlement = _settlement(store, row)
    outstanding_transport = [
        t["code"]
        for t in _transport_rows(store, int(row["id"]))
        if t["status"] in ("booked", "arrived")
    ]
    problems: list[str] = []
    if row["status"] in ("dispatched", "coupled", "hauled_clear"):
        if authority is None:
            problems.append("no active authority for the occupied section")
        elif _moment(authority["expires_at"]) <= now:
            problems.append(
                f"authority {authority['code']} expired" f" {authority['expires_at']}"
            )
    if welfare["overdue"]:
        problems.append(
            f"welfare check overdue: {welfare['minutes_since_check']}"
            f" minutes since the last check with"
            f" {passengers['remaining']} aboard"
        )
    if not passengers["balanced"]:
        problems.append("passenger reconciliation does not balance")
    if row["status"] in ("line_reopened", "closed") and passengers["remaining"]:
        problems.append(
            f"{passengers['remaining']} passengers still aboard"
            " after the line reopened"
        )
    if outstanding_transport and row["status"] in ("line_reopened", "closed"):
        problems.append(
            "onward transport still outstanding: "
            + ", ".join(str(c) for c in outstanding_transport)
        )
    if row["status"] == "closed" and settlement["cost_rows"] == 0:
        problems.append("closed with no costs recorded")
    return {
        "compliant": not problems,
        "problems": problems,
        "authority_in_date": authority is not None
        and _moment(authority["expires_at"]) > now,
        "welfare_overdue": welfare["overdue"],
        "reconciliation_balanced": passengers["balanced"],
        "passengers_remaining": passengers["remaining"],
        "costs_recorded": settlement["cost_rows"] > 0,
        "line_reopened": row["line_reopened_at"] is not None,
        "transport_outstanding": outstanding_transport,
    }


def _rescue_view(store: Store, row: dict[str, Any], now: datetime) -> dict[str, Any]:
    service = get_service(store, int(row["service_id"]))
    section = get_section(store, int(row["section_id"]))
    authority = _active_authority(store, int(row["id"]))
    end = row["closed_at"] or row["cancelled_at"]
    elapsed = _minutes_between(row["reported_at"], end or now)
    return {
        "id": row["id"],
        "code": row["code"],
        "service": service["code"],
        "service_date": service["service_date"],
        "section": section["code"],
        "chainage_m": row["chainage_m"],
        "cause": row["cause"],
        "description": row["description"] or None,
        "status": row["status"],
        "reported_at": row["reported_at"],
        "reported_by": _person_code(store, row["reported_by_id"]),
        "passengers": _passengers(store, row),
        "failed_locomotive": _loco_number(store, _failed_loco_id(store, row)),
        "failed_train_weight": format_tonnes(int(row["failed_train_weight_kg"])),
        "failed_train_weight_kg": row["failed_train_weight_kg"],
        "braked_weight_kg": row["braked_weight_kg"],
        "assessed_at": row["assessed_at"],
        "assessed_by": _person_code(store, row["assessed_by_id"]),
        "haul_to": _station_code(store, row["haul_to_station_id"]),
        "estimated_clear_minutes": row["estimated_clear_minutes"],
        "rescue_locomotive": _loco_number(store, row["rescue_loco_id"]),
        "driver": _person_code(store, row["driver_id"]),
        "fireman": _person_code(store, row["fireman_id"]),
        "dispatched_at": row["dispatched_at"],
        "coupled_at": row["coupled_at"],
        "hauled_clear_at": row["hauled_clear_at"],
        "cleared_to": _station_code(store, row["cleared_to_station_id"]),
        "line_reopened_at": row["line_reopened_at"],
        "reopened_by": _person_code(store, row["reopened_by_id"]),
        "delay_minutes": row["delay_minutes"],
        "closed_at": row["closed_at"],
        "cancelled_at": row["cancelled_at"],
        "cancel_reason": row["cancel_reason"] or None,
        "elapsed_minutes": elapsed,
        "minutes_to_assess": (
            _minutes_between(row["reported_at"], row["assessed_at"])
            if row["assessed_at"]
            else None
        ),
        "minutes_to_dispatch": (
            _minutes_between(row["reported_at"], row["dispatched_at"])
            if row["dispatched_at"]
            else None
        ),
        "minutes_to_couple": (
            _minutes_between(row["reported_at"], row["coupled_at"])
            if row["coupled_at"]
            else None
        ),
        "minutes_to_clear": (
            _minutes_between(row["reported_at"], row["hauled_clear_at"])
            if row["hauled_clear_at"]
            else None
        ),
        "minutes_to_reopen": (
            _minutes_between(row["reported_at"], row["line_reopened_at"])
            if row["line_reopened_at"]
            else None
        ),
        "authority": (_authority_view(store, authority, now) if authority else None),
        "welfare": _welfare_state(store, row, now),
        "settlement": _settlement(store, row),
        "compliance": _compliance(store, row, now),
    }


def _log(
    store: Store,
    rescue_id: int,
    at: datetime,
    kind: str,
    summary: str,
    *,
    delay_minutes: int = 0,
    recorded_by_id: int | None = None,
) -> None:
    store.execute(
        "INSERT INTO rescue_timeline (rescue_id, at, kind, summary,"
        " delay_minutes, recorded_by_id, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            rescue_id,
            format_moment(at),
            kind,
            summary,
            delay_minutes,
            recorded_by_id,
            now_iso(),
        ),
    )


def _finish(
    store: Store,
    actor: str,
    action: str,
    rescue_id: int,
    details: dict[str, Any],
    now: datetime,
) -> dict[str, Any]:
    """Audit a rescue mutation and return its fresh view."""
    store.audit(actor, action, "rescue", rescue_id, details)
    return _rescue_view(store, get_rescue(store, rescue_id), now)


def _live_rescue(store: Store, ref: str | int) -> dict[str, Any]:
    row = get_rescue(store, ref)
    if row["status"] not in RESCUE_LIVE:
        raise ConflictError(f"{row['code']} is {row['status']}")
    return row


def _require_moment_order(
    row: dict[str, Any], at: datetime, after: str | None, what: str
) -> None:
    if at < _moment(row["reported_at"]):
        raise ValidationError(
            f"{what} at {format_moment(at)} is before the rescue was"
            f" reported {row['reported_at']}"
        )
    if after is not None and at < _moment(after):
        raise ValidationError(f"{what} at {format_moment(at)} is before {after}")


def _require_authority_in_date(
    store: Store, row: dict[str, Any], at: datetime, movement: str
) -> dict[str, Any]:
    authority = _active_authority(store, int(row["id"]))
    if authority is None:
        raise ConflictError(
            f"{row['code']} has no active authority; the signalman must"
            f" issue one before {movement} into the occupied section"
        )
    if _moment(authority["expires_at"]) <= at:
        raise ConflictError(
            f"authority {authority['code']} expired"
            f" {authority['expires_at']}; {movement} at"
            f" {format_moment(at)} is blocked until it is renewed"
        )
    if _moment(authority["issued_at"]) > at:
        raise ConflictError(
            f"authority {authority['code']} is not issued until"
            f" {authority['issued_at']}"
        )
    return authority


def _require_competency_any(
    store: Store,
    person: dict[str, Any],
    roles: tuple[str, ...],
    on: date,
    what: str,
) -> str:
    for role in roles:
        try:
            require_competency(store, person, role, on)
        except ConflictError:
            continue
        return role
    raise ConflictError(
        f"{person['code']} holds none of {', '.join(roles)} in date;"
        f" {what} needs one of those"
    )


def report_rescue(
    store: Store,
    actor: str | None,
    *,
    service_ref: str | int,
    section_ref: str | int,
    chainage_m: int,
    cause: str,
    passengers_aboard: int,
    vulnerable_aboard: int = 0,
    description: str = "",
    reported_by_ref: str | int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A service has failed in a section; open the rescue incident."""
    actor = require_actor(actor)
    at = _now(at)
    cause = require_choice(cause, CAUSES, "cause")
    require_int_range(chainage_m, what="chainage_m", low=0, high=100_000)
    require_int_range(passengers_aboard, what="passengers aboard", low=0, high=2000)
    require_int_range(vulnerable_aboard, what="vulnerable passengers", low=0, high=2000)
    if vulnerable_aboard > passengers_aboard:
        raise ValidationError("vulnerable passengers cannot outnumber those aboard")
    with store.write():
        service = get_service(store, service_ref, on=at.date())
        if service["status"] not in ("planned", "confirmed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']};"
                " only a train still out on the line can fail"
            )
        depart = datetime.combine(at.date(), datetime.min.time()) + timedelta(
            minutes=int(service["depart_min"])
        )
        arrive = datetime.combine(at.date(), datetime.min.time()) + timedelta(
            minutes=int(service["arrive_min"])
        )
        if at < depart - timedelta(minutes=60) or at > arrive + timedelta(minutes=360):
            raise ValidationError(
                f"service {service['code']} runs"
                f" {format_moment(depart)} to {format_moment(arrive)};"
                f" a failure reported {format_moment(at)} is outside"
                " that window"
            )
        section = get_section(store, section_ref)
        route = sections_between(
            store,
            int(service["from_station_id"]),
            int(service["to_station_id"]),
        )
        if int(section["id"]) not in [int(s["id"]) for s in route]:
            raise ValidationError(
                f"section {section['code']} is not on the route of"
                f" service {service['code']}"
            )
        if chainage_m > int(section["length_m"]):
            raise ValidationError(
                f"chainage {chainage_m}m is beyond section"
                f" {section['code']}, which is {section['length_m']}m long"
            )
        formation = get_formation(store, int(service["formation_id"]))
        failed_loco = get_locomotive(store, int(formation["locomotive_id"]))
        vehicles = formation_vehicles(store, int(formation["id"]))
        seats = sum(int(v["seats"]) for v in vehicles)
        if passengers_aboard > seats:
            raise ValidationError(
                f"{passengers_aboard} passengers aboard but formation"
                f" {formation['code']} seats {seats}"
            )
        live_service = store.one(
            "SELECT code FROM rescues WHERE service_id = ?"
            " AND status NOT IN ('closed', 'cancelled')",
            (service["id"],),
        )
        if live_service is not None:
            raise ConflictError(
                f"service {service['code']} already has live rescue"
                f" {live_service['code']}"
            )
        live_section = store.one(
            "SELECT code FROM rescues WHERE section_id = ?"
            " AND status NOT IN ('closed', 'cancelled')",
            (section["id"],),
        )
        if live_section is not None:
            raise ConflictError(
                f"section {section['code']} already has live rescue"
                f" {live_section['code']} occupying it"
            )
        failed_weight = int(failed_loco["weight_kg"]) + sum(
            int(v["weight_kg"]) for v in vehicles
        )
        # The failed locomotive's brakes are treated as isolated; only
        # the vehicles contribute braked weight to the dead train.
        braked = int(
            sum(
                int(v["weight_kg"]) * _BRAKE_FACTOR[str(v["brake_type"])]
                for v in vehicles
            )
        )
        reported_by_id = None
        if reported_by_ref is not None:
            reported_by_id = int(get_person(store, reported_by_ref)["id"])
        code = next_code(store, "rescues", "RES")
        rescue_id = store.execute(
            "INSERT INTO rescues (code, service_id, section_id,"
            " chainage_m, cause, description, reported_at,"
            " reported_by_id, passengers_aboard, vulnerable_aboard,"
            " failed_train_weight_kg, braked_weight_kg, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'reported', ?)",
            (
                code,
                service["id"],
                section["id"],
                chainage_m,
                cause,
                description.strip(),
                format_moment(at),
                reported_by_id,
                passengers_aboard,
                vulnerable_aboard,
                failed_weight,
                braked,
                now_iso(),
            ),
        )
        _log(
            store,
            rescue_id,
            at,
            "reported",
            f"Service {service['code']} failed in section"
            f" {section['code']} at {chainage_m}m: {cause},"
            f" {passengers_aboard} aboard",
            recorded_by_id=reported_by_id,
        )
        return _finish(
            store,
            actor,
            "rescue.report",
            rescue_id,
            {"code": code, "service": service["code"], "cause": cause},
            at,
        )


def assess(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    assessed_by_ref: str | int,
    haul_to_station_ref: str | int | None = None,
    estimated_clear_minutes: int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Assess the failure and name where the dead train will clear to."""
    actor = require_actor(actor)
    at = _now(at)
    if estimated_clear_minutes is not None:
        require_int_range(
            estimated_clear_minutes,
            what="estimated clear minutes",
            low=1,
            high=2880,
        )
    with store.write():
        row = get_rescue(store, ref)
        check_transition("rescue", row["status"], "assessed", RESCUE_STATUSES)
        _require_moment_order(row, at, None, "assessment")
        assessor = get_person(store, assessed_by_ref)
        _require_competency_any(
            store, assessor, ASSESSOR_ROLES, at.date(), "assessment"
        )
        haul_to_id = None
        if haul_to_station_ref is not None:
            station = get_station(store, haul_to_station_ref)
            section = get_section(store, int(row["section_id"]))
            ends = {int(section["from_station_id"]), int(section["to_station_id"])}
            if int(station["id"]) not in ends:
                raise ValidationError(
                    f"{station['code']} is not an end of section"
                    f" {section['code']}; the dead train clears to one"
                    " end of the occupied section"
                )
            haul_to_id = int(station["id"])
        store.execute(
            "UPDATE rescues SET status = 'assessed', assessed_at = ?,"
            " assessed_by_id = ?, assessment_notes = ?,"
            " haul_to_station_id = ?, estimated_clear_minutes = ?"
            " WHERE id = ?",
            (
                format_moment(at),
                assessor["id"],
                notes.strip(),
                haul_to_id,
                estimated_clear_minutes,
                row["id"],
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "assessed",
            f"Assessed by {assessor['code']}"
            + (
                f"; haul clear to {_station_code(store, haul_to_id)}"
                if haul_to_id
                else ""
            ),
            recorded_by_id=int(assessor["id"]),
        )
        return _finish(
            store,
            actor,
            "rescue.assess",
            int(row["id"]),
            {"code": row["code"], "by": assessor["code"]},
            at,
        )


def issue_authority(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    issued_by_ref: str | int,
    authority_type: str = "token",
    valid_minutes: int = 120,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """The signalman's authority to enter the occupied section.

    Renewal supersedes the previous authority; the old row stays as
    the record of what was in force when.
    """
    actor = require_actor(actor)
    at = _now(at)
    authority_type = require_choice(authority_type, AUTHORITY_TYPES, "authority type")
    require_int_range(valid_minutes, what="valid minutes", low=15, high=480)
    with store.write():
        row = get_rescue(store, ref)
        if row["status"] not in (
            "assessed",
            "dispatched",
            "coupled",
            "hauled_clear",
        ):
            raise ConflictError(
                f"{row['code']} is {row['status']}; authority is issued"
                " once assessed and before the line reopens"
            )
        _require_moment_order(row, at, None, "authority")
        section = get_section(store, int(row["section_id"]))
        if section["track"] == "double" and authority_type != "block":
            raise ValidationError(
                f"section {section['code']} is double track; entry is"
                " under block authority, not a token"
            )
        if section["track"] == "single" and not section["token_block"]:
            if authority_type == "token":
                raise ValidationError(
                    f"section {section['code']} has no token block;"
                    " use pilotman working"
                )
        issuer = get_person(store, issued_by_ref)
        require_competency(store, issuer, "signalman", at.date())
        previous = _active_authority(store, int(row["id"]))
        if previous is not None:
            store.execute(
                "UPDATE rescue_authorities SET status = 'superseded'" " WHERE id = ?",
                (previous["id"],),
            )
        code = next_code(store, "rescue_authorities", "AUTH")
        expires = at + timedelta(minutes=valid_minutes)
        authority_id = store.execute(
            "INSERT INTO rescue_authorities (code, rescue_id,"
            " section_id, authority_type, issued_by_id, issued_at,"
            " expires_at, status, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)",
            (
                code,
                row["id"],
                section["id"],
                authority_type,
                issuer["id"],
                format_moment(at),
                format_moment(expires),
                notes.strip(),
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "authority_issued",
            f"{authority_type} authority {code} issued by"
            f" {issuer['code']}, expires {format_moment(expires)}",
            recorded_by_id=int(issuer["id"]),
        )
        view = _finish(
            store,
            actor,
            "rescue.authority",
            int(row["id"]),
            {"code": row["code"], "authority": code},
            at,
        )
        issued = store.one(
            "SELECT * FROM rescue_authorities WHERE id = ?", (authority_id,)
        )
        view["issued_authority"] = _authority_view(store, issued or {}, at)
        return view


def surrender_authority(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Hand the token back once the rescue train is clear."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_rescue(store, ref)
        if row["status"] not in ("hauled_clear", "line_reopened"):
            raise ConflictError(
                f"{row['code']} is {row['status']}; the authority is"
                " surrendered once the dead train is hauled clear"
            )
        _require_moment_order(row, at, row["hauled_clear_at"], "surrender")
        authority = _active_authority(store, int(row["id"]))
        if authority is None:
            raise ConflictError(f"{row['code']} has no active authority")
        _require_moment_order(row, at, authority["issued_at"], "surrender")
        store.execute(
            "UPDATE rescue_authorities SET status = 'surrendered',"
            " surrendered_at = ? WHERE id = ?",
            (format_moment(at), authority["id"]),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "authority_surrendered",
            f"Authority {authority['code']} surrendered",
        )
        return _finish(
            store,
            actor,
            "rescue.surrender",
            int(row["id"]),
            {"code": row["code"], "authority": authority["code"]},
            at,
        )


def effective_trailing_limit_kg(loco: dict[str, Any], section: dict[str, Any]) -> int:
    """Trailing limit reduced on gradients steeper than 1 in 50."""
    limit = int(loco["max_trailing_kg"])
    gradient = int(section["gradient_denominator"])
    if 0 < gradient < STEEP_GRADIENT_DENOMINATOR:
        limit = limit * gradient // STEEP_GRADIENT_DENOMINATOR
    return limit


def dispatch(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    rescue_loco_ref: str | int,
    driver_ref: str | int,
    fireman_ref: str | int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Send the rescue locomotive into the occupied section.

    Authority in date, engine fit and strong enough for the dead
    train on this gradient, combined braked ratio at least half,
    driver route-knowledgeable, fireman aboard a steam engine.
    """
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_rescue(store, ref)
        check_transition("rescue", row["status"], "dispatched", RESCUE_STATUSES)
        _require_moment_order(row, at, row["assessed_at"], "dispatch")
        _require_authority_in_date(store, row, at, "dispatch")
        loco = get_locomotive(store, rescue_loco_ref)
        if int(loco["id"]) == _failed_loco_id(store, row):
            raise FitnessError(
                f"locomotive {loco['number']} is the failed engine;"
                " it cannot rescue itself"
            )
        problems = locomotive_fitness(loco, at.date())
        problems.extend(
            f"open {d['severity']} defect: {d['title']}"
            for d in open_blocking_defects(store, "locomotive", int(loco["id"]))
        )
        if problems:
            raise FitnessError(
                f"locomotive {loco['number']} cannot go to the rescue:"
                f" {'; '.join(problems)}"
            )
        busy = store.one(
            "SELECT code FROM rescues WHERE rescue_loco_id = ?"
            " AND status NOT IN ('closed', 'cancelled') AND id <> ?",
            (loco["id"], row["id"]),
        )
        if busy is not None:
            raise ConflictError(
                f"locomotive {loco['number']} is already the rescue"
                f" engine on {busy['code']}"
            )
        section = get_section(store, int(row["section_id"]))
        limit = effective_trailing_limit_kg(loco, section)
        failed_weight = int(row["failed_train_weight_kg"])
        if failed_weight > limit:
            raise FitnessError(
                f"the dead train weighs {format_tonnes(failed_weight)};"
                f" locomotive {loco['number']} may haul"
                f" {format_tonnes(limit)} on section {section['code']}"
            )
        combined_weight = failed_weight + int(loco["weight_kg"])
        combined_braked = int(row["braked_weight_kg"]) + int(loco["weight_kg"])
        ratio = combined_braked / combined_weight if combined_weight else 0.0
        if ratio < MIN_BRAKED_RATIO:
            raise FitnessError(
                f"combined braked weight ratio {ratio:.0%} is below the"
                f" {MIN_BRAKED_RATIO:.0%} minimum for the rescue move"
            )
        driver = get_person(store, driver_ref)
        require_competency(store, driver, "driver", at.date())
        knowledge = store.one(
            "SELECT expires_on FROM route_knowledge"
            " WHERE person_id = ? AND section_id = ?",
            (driver["id"], section["id"]),
        )
        if knowledge is None or str(knowledge["expires_on"]) < at.date().isoformat():
            raise ConflictError(
                f"{driver['code']} holds no route knowledge in date for"
                f" section {section['code']}"
            )
        fireman_id = None
        if loco["kind"] == "steam" and fireman_ref is None:
            raise ValidationError(
                f"steam locomotive {loco['number']} needs a fireman" " for the rescue"
            )
        if fireman_ref is not None:
            fireman = get_person(store, fireman_ref)
            if int(fireman["id"]) == int(driver["id"]):
                raise ValidationError("driver and fireman are the same person")
            require_competency(store, fireman, "fireman", at.date())
            fireman_id = int(fireman["id"])
        store.execute(
            "UPDATE rescues SET status = 'dispatched',"
            " rescue_loco_id = ?, driver_id = ?, fireman_id = ?,"
            " dispatched_at = ? WHERE id = ?",
            (loco["id"], driver["id"], fireman_id, format_moment(at), row["id"]),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "dispatched",
            f"Rescue locomotive {loco['number']} dispatched with"
            f" driver {driver['code']}",
            recorded_by_id=int(driver["id"]),
        )
        view = _finish(
            store,
            actor,
            "rescue.dispatch",
            int(row["id"]),
            {"code": row["code"], "locomotive": loco["number"]},
            at,
        )
        view["haulage"] = {
            "dead_train_kg": failed_weight,
            "effective_limit_kg": limit,
            "combined_braked_ratio_percent": round(ratio * 100, 1),
        }
        return view


def couple(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    brake_test_passed: bool = True,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Couple to the dead train and prove the brakes through it."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_rescue(store, ref)
        check_transition("rescue", row["status"], "coupled", RESCUE_STATUSES)
        _require_moment_order(row, at, row["dispatched_at"], "coupling")
        _require_authority_in_date(store, row, at, "coupling")
        if not brake_test_passed:
            raise FitnessError(
                "the brake test through the dead train failed;"
                " the rescue does not move it until the brakes prove"
            )
        store.execute(
            "UPDATE rescues SET status = 'coupled', coupled_at = ?" " WHERE id = ?",
            (format_moment(at), row["id"]),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "coupled",
            "Coupled to the failed train; brake test passed",
        )
        return _finish(
            store, actor, "rescue.couple", int(row["id"]), {"code": row["code"]}, at
        )


def haul_clear(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    cleared_to_station_ref: str | int,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Haul the dead train out of the occupied section."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_rescue(store, ref)
        check_transition("rescue", row["status"], "hauled_clear", RESCUE_STATUSES)
        _require_moment_order(row, at, row["coupled_at"], "hauling clear")
        _require_authority_in_date(store, row, at, "hauling")
        station = get_station(store, cleared_to_station_ref)
        section = get_section(store, int(row["section_id"]))
        ends = {int(section["from_station_id"]), int(section["to_station_id"])}
        if int(station["id"]) not in ends:
            raise ValidationError(
                f"{station['code']} is not an end of section" f" {section['code']}"
            )
        if row["haul_to_station_id"] is not None and int(station["id"]) != int(
            row["haul_to_station_id"]
        ):
            raise ConflictError(
                f"the assessment said haul clear to"
                f" {_station_code(store, row['haul_to_station_id'])};"
                f" not {station['code']}"
            )
        store.execute(
            "UPDATE rescues SET status = 'hauled_clear',"
            " hauled_clear_at = ?, cleared_to_station_id = ?"
            " WHERE id = ?",
            (format_moment(at), station["id"], row["id"]),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "hauled_clear",
            f"Dead train hauled clear to {station['code']}",
        )
        return _finish(
            store,
            actor,
            "rescue.haul_clear",
            int(row["id"]),
            {"code": row["code"], "cleared_to": station["code"]},
            at,
        )


def reopen_line(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reopened_by_ref: str | int,
    inspection_passed: bool = True,
    delay_minutes: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Reopen the section once clear, inspected and token surrendered."""
    actor = require_actor(actor)
    at = _now(at)
    if delay_minutes is not None:
        require_int_range(delay_minutes, what="delay minutes", low=0, high=100_000)
    with store.write():
        row = get_rescue(store, ref)
        check_transition("rescue", row["status"], "line_reopened", RESCUE_STATUSES)
        _require_moment_order(row, at, row["hauled_clear_at"], "reopening")
        if row["cause"] in ("derailment", "obstruction") and not inspection_passed:
            raise FitnessError(
                f"a {row['cause']} rescue needs the section inspected"
                " and passed before the line reopens"
            )
        authority = _active_authority(store, int(row["id"]))
        if authority is not None:
            raise ConflictError(
                f"authority {authority['code']} is still out;"
                " surrender it before the line reopens"
            )
        signalman = get_person(store, reopened_by_ref)
        require_competency(store, signalman, "signalman", at.date())
        if delay_minutes is None:
            delay_minutes = _minutes_between(row["reported_at"], at)
        store.execute(
            "UPDATE rescues SET status = 'line_reopened',"
            " line_reopened_at = ?, reopened_by_id = ?,"
            " delay_minutes = ? WHERE id = ?",
            (format_moment(at), signalman["id"], delay_minutes, row["id"]),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "line_reopened",
            f"Line reopened by {signalman['code']};"
            f" {delay_minutes} delay minutes attributed",
            delay_minutes=delay_minutes,
            recorded_by_id=int(signalman["id"]),
        )
        return _finish(
            store,
            actor,
            "rescue.reopen",
            int(row["id"]),
            {"code": row["code"], "delay_minutes": delay_minutes},
            at,
        )


def detrain(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    count: int,
    vulnerable_count: int = 0,
    method: str = "lineside",
    destination_station_ref: str | int | None = None,
    supervised_by_ref: str | int | None = None,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Detrain some of the passengers; the reconciliation must hold."""
    actor = require_actor(actor)
    at = _now(at)
    method = require_choice(method, DETRAIN_METHODS, "detrainment method")
    require_int_range(count, what="detrained count", low=1, high=2000)
    require_int_range(vulnerable_count, what="vulnerable detrained", low=0, high=2000)
    if vulnerable_count > count:
        raise ValidationError("vulnerable detrained cannot outnumber those detrained")
    with store.write():
        row = _live_rescue(store, ref)
        _require_moment_order(row, at, None, "detrainment")
        passengers = _passengers(store, row)
        if count > passengers["remaining"]:
            raise ConflictError(
                f"only {passengers['remaining']} passengers remain"
                f" aboard {row['code']}; {count} cannot detrain"
            )
        if vulnerable_count > passengers["vulnerable_remaining"]:
            raise ConflictError(
                f"only {passengers['vulnerable_remaining']} vulnerable"
                f" passengers remain aboard {row['code']}"
            )
        destination_id = None
        if method == "platform" and destination_station_ref is None:
            raise ValidationError("a platform detrainment names the station")
        if destination_station_ref is not None:
            destination_id = int(get_station(store, destination_station_ref)["id"])
        supervised_id = None
        if method in ("lineside", "ladder") and supervised_by_ref is None:
            raise ValidationError(
                f"a {method} detrainment is supervised; name who" " supervised it"
            )
        if supervised_by_ref is not None:
            supervisor = get_person(store, supervised_by_ref)
            _require_competency_any(
                store,
                supervisor,
                ("guard", "station_master"),
                at.date(),
                "detrainment supervision",
            )
            supervised_id = int(supervisor["id"])
        store.execute(
            "INSERT INTO rescue_detrainments (rescue_id, at,"
            " passenger_count, vulnerable_count, method,"
            " destination_station_id, supervised_by_id, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                format_moment(at),
                count,
                vulnerable_count,
                method,
                destination_id,
                supervised_id,
                notes.strip(),
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "detrainment",
            f"{count} passengers detrained by {method}"
            f" ({vulnerable_count} vulnerable);"
            f" {passengers['remaining'] - count} remain aboard",
            recorded_by_id=supervised_id,
        )
        return _finish(
            store,
            actor,
            "rescue.detrain",
            int(row["id"]),
            {"code": row["code"], "count": count, "method": method},
            at,
        )


def welfare_check(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    checked_by_ref: str | int,
    passengers_present: int | None = None,
    water_provided: bool = False,
    food_provided: bool = False,
    medical_needed: bool = False,
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """A welfare check on those still waiting; headcount must agree."""
    actor = require_actor(actor)
    at = _now(at)
    if passengers_present is not None:
        require_int_range(
            passengers_present, what="passengers present", low=0, high=2000
        )
    with store.write():
        row = _live_rescue(store, ref)
        _require_moment_order(row, at, None, "welfare check")
        passengers = _passengers(store, row)
        if passengers["remaining"] == 0:
            raise ConflictError(
                f"nobody remains aboard {row['code']};" " no welfare check is due"
            )
        if passengers_present is None:
            passengers_present = int(passengers["remaining"])
        if passengers_present != passengers["remaining"]:
            raise ConflictError(
                f"headcount says {passengers_present} present but the"
                f" reconciliation says {passengers['remaining']} remain"
                " aboard; resolve the discrepancy before filing"
            )
        checker = get_person(store, checked_by_ref)
        _require_competency_any(
            store,
            checker,
            ("guard", "station_master", "ticket_inspector"),
            at.date(),
            "a welfare check",
        )
        store.execute(
            "INSERT INTO rescue_welfare_checks (rescue_id, at,"
            " checked_by_id, passengers_present, water_provided,"
            " food_provided, medical_needed, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                format_moment(at),
                checker["id"],
                passengers_present,
                int(water_provided),
                int(food_provided),
                int(medical_needed),
                notes.strip(),
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "welfare_check",
            f"Welfare check by {checker['code']}:"
            f" {passengers_present} present"
            + ("; medical help needed" if medical_needed else ""),
            recorded_by_id=int(checker["id"]),
        )
        return _finish(
            store,
            actor,
            "rescue.welfare",
            int(row["id"]),
            {"code": row["code"], "by": checker["code"]},
            at,
        )


def _transport_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "code": row["code"],
        "kind": row["kind"],
        "provider": row["provider"],
        "capacity": row["capacity"],
        "reference": row["reference"] or None,
        "booked_at": row["booked_at"],
        "departs_at": row["departs_at"],
        "arrived_at": row["arrived_at"],
        "departed_at": row["departed_at"],
        "completed_at": row["completed_at"],
        "passengers_carried": row["passengers_carried"],
        "cost_cents": row["cost_cents"],
        "status": row["status"],
    }


def book_transport(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    provider: str,
    capacity: int,
    cost_cents: int = 0,
    departs_at: datetime | None = None,
    reference: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """Book a bus, minibus, taxi or ambulance for onward travel."""
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, TRANSPORT_KINDS, "transport kind")
    provider = require_text(provider, what="transport provider", max_len=160)
    cap = TRANSPORT_CAPACITY_CAPS[kind]
    require_int_range(capacity, what="capacity", low=1, high=cap)
    require_int_range(cost_cents, what="transport cost", low=0, high=100_000_000)
    if departs_at is not None and departs_at < at:
        raise ValidationError("onward transport departs before it is booked")
    with store.write():
        row = _live_rescue(store, ref)
        _require_moment_order(row, at, None, "transport booking")
        if int(row["passengers_aboard"]) == 0:
            raise ConflictError(
                f"{row['code']} carried no passengers;" " no onward transport is needed"
            )
        code = next_code(store, "rescue_transport", "RTP")
        transport_id = store.execute(
            "INSERT INTO rescue_transport (code, rescue_id, kind,"
            " provider, capacity, reference, booked_at, departs_at,"
            " cost_cents, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'booked', ?)",
            (
                code,
                row["id"],
                kind,
                provider,
                capacity,
                reference.strip(),
                format_moment(at),
                format_moment(departs_at) if departs_at else None,
                cost_cents,
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "transport_booked",
            f"{kind} booked from {provider} for {capacity},"
            f" {format_money(cost_cents)}",
        )
        view = _finish(
            store,
            actor,
            "rescue.transport",
            int(row["id"]),
            {"code": row["code"], "transport": code, "kind": kind},
            at,
        )
        booked = store.one(
            "SELECT * FROM rescue_transport WHERE id = ?", (transport_id,)
        )
        view["transport"] = _transport_view(booked or {})
        return view


def update_transport(
    store: Store,
    actor: str | None,
    transport_ref: str | int,
    *,
    status: str,
    passengers_carried: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Move onward transport through arrived/departed/completed.

    It may only carry passengers who have actually detrained.
    """
    actor = require_actor(actor)
    at = _now(at)
    if passengers_carried is not None:
        require_int_range(
            passengers_carried, what="passengers carried", low=0, high=2000
        )
    with store.write():
        transport = get_transport(store, transport_ref)
        check_transition(
            "rescue transport", transport["status"], status, TRANSPORT_STATUSES
        )
        row = get_rescue(store, int(transport["rescue_id"]))
        _require_moment_order(row, at, transport["booked_at"], "transport update")
        carried = int(transport["passengers_carried"])
        if status == "departed":
            if passengers_carried is None:
                raise ValidationError("a departing vehicle states how many it carries")
            if passengers_carried > int(transport["capacity"]):
                raise ValidationError(
                    f"{transport['code']} seats {transport['capacity']};"
                    f" it cannot carry {passengers_carried}"
                )
            passengers = _passengers(store, row)
            already = int(passengers["carried_onward"])
            if already + passengers_carried > int(passengers["detrained"]):
                raise ConflictError(
                    f"only {passengers['detrained']} passengers have"
                    f" detrained and {already} are already carried;"
                    f" {passengers_carried} more cannot board"
                )
            carried = passengers_carried
        elif passengers_carried is not None:
            raise ValidationError(
                "passengers carried is stated when the vehicle departs"
            )
        column = {
            "arrived": "arrived_at",
            "departed": "departed_at",
            "completed": "completed_at",
        }.get(status)
        if column is not None:
            store.execute(
                f"UPDATE rescue_transport SET status = ?, {column} = ?,"  # noqa: S608
                " passengers_carried = ? WHERE id = ?",
                (status, format_moment(at), carried, transport["id"]),
            )
        else:
            store.execute(
                "UPDATE rescue_transport SET status = ? WHERE id = ?",
                (status, transport["id"]),
            )
        _log(
            store,
            int(row["id"]),
            at,
            "transport_update",
            f"Transport {transport['code']} {status}"
            + (f" carrying {carried}" if status == "departed" else ""),
        )
        view = _finish(
            store,
            actor,
            "rescue.transport_update",
            int(row["id"]),
            {"code": row["code"], "transport": transport["code"]},
            at,
        )
        updated = store.one(
            "SELECT * FROM rescue_transport WHERE id = ?", (transport["id"],)
        )
        view["transport"] = _transport_view(updated or {})
        return view


def log_entry(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    summary: str,
    delay_minutes: int = 0,
    recorded_by_ref: str | int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """A hand-written timeline entry; transitions log themselves."""
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, LOGGABLE_KINDS, "timeline kind")
    summary = require_text(summary, what="timeline summary", max_len=300)
    require_int_range(delay_minutes, what="delay minutes", low=0, high=100_000)
    with store.write():
        row = _live_rescue(store, ref)
        _require_moment_order(row, at, None, "timeline entry")
        entries = _timeline_rows(store, int(row["id"]))
        if entries and at < _moment(entries[-1]["at"]):
            raise ValidationError(
                "the timeline is chronological; the last entry is"
                f" {entries[-1]['at']}"
            )
        recorded_id = None
        if recorded_by_ref is not None:
            recorded_id = int(get_person(store, recorded_by_ref)["id"])
        _log(
            store,
            int(row["id"]),
            at,
            kind,
            summary,
            delay_minutes=delay_minutes,
            recorded_by_id=recorded_id,
        )
        return _finish(
            store,
            actor,
            "rescue.log",
            int(row["id"]),
            {"code": row["code"], "kind": kind},
            at,
        )


def record_cancellation(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    service_ref: str | int,
    service_on: date | None = None,
    passengers_affected: int = 0,
    refund_liability_cents: int | None = None,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Record a knock-on cancelled service and its refund liability.

    The service itself is flipped to cancelled through the timetable
    machine, so the two records can never disagree.
    """
    actor = require_actor(actor)
    at = _now(at)
    require_int_range(passengers_affected, what="passengers affected", low=0, high=2000)
    if refund_liability_cents is not None:
        require_int_range(
            refund_liability_cents,
            what="refund liability",
            low=0,
            high=1_000_000_000,
        )
    with store.write():
        row = _live_rescue(store, ref)
        _require_moment_order(row, at, None, "cancellation")
        service = get_service(store, service_ref, on=service_on or at.date())
        if int(service["id"]) == int(row["service_id"]):
            raise ValidationError(
                "the failed service itself is not a knock-on cancellation"
            )
        if str(service["service_date"]) < at.date().isoformat():
            raise ValidationError(
                f"service {service['code']} ran {service['service_date']},"
                " before this rescue"
            )
        if service["status"] not in ("planned", "confirmed"):
            raise ConflictError(
                f"service {service['code']} is {service['status']};"
                " only a service still to run can be cancelled"
            )
        existing = store.one(
            "SELECT id FROM rescue_cancellations"
            " WHERE rescue_id = ? AND service_id = ?",
            (row["id"], service["id"]),
        )
        if existing is not None:
            raise ConflictError(
                f"service {service['code']} is already recorded"
                f" against {row['code']}"
            )
        if refund_liability_cents is None:
            refund_liability_cents = (
                passengers_affected * DEFAULT_REFUND_CENTS_PER_PASSENGER
            )
        set_service_status(store, actor, int(service["id"]), "cancelled")
        store.execute(
            "INSERT INTO rescue_cancellations (rescue_id, service_id,"
            " passengers_affected, refund_liability_cents,"
            " recorded_at, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                service["id"],
                passengers_affected,
                refund_liability_cents,
                format_moment(at),
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "cancellation",
            f"Service {service['code']} cancelled;"
            f" {passengers_affected} affected, refund liability"
            f" {format_money(refund_liability_cents)}",
        )
        view = _finish(
            store,
            actor,
            "rescue.cancellation",
            int(row["id"]),
            {"code": row["code"], "service": service["code"]},
            at,
        )
        view["cancellation"] = {
            "service": service["code"],
            "service_date": service["service_date"],
            "passengers_affected": passengers_affected,
            "refund_liability_cents": refund_liability_cents,
        }
        return view


def record_cost(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    kind: str,
    amount_cents: int,
    coal_kg: int | None = None,
    crew_minutes: int | None = None,
    vouchers_issued: int | None = None,
    incurred_on: date | None = None,
    reference: str = "",
    notes: str = "",
    at: datetime | None = None,
) -> dict[str, Any]:
    """A settlement cost: coal, crew, vouchers, infrastructure, other.

    Onward transport is costed on its booking, not here, so the
    settlement can never count it twice.
    """
    actor = require_actor(actor)
    at = _now(at)
    kind = require_choice(kind, COST_KINDS, "cost kind")
    require_int_range(amount_cents, what="cost", low=0, high=1_000_000_000)
    for value, what, expected in (
        (coal_kg, "coal_kg", "coal"),
        (crew_minutes, "crew minutes", "crew"),
        (vouchers_issued, "vouchers issued", "compensation_vouchers"),
    ):
        if kind == expected and value is None:
            raise ValidationError(f"a {kind} cost states its {what}")
        if kind != expected and value is not None:
            raise ValidationError(f"only a {expected} cost states {what}")
        if value is not None:
            require_int_range(value, what=what, low=1, high=1_000_000)
    with store.write():
        row = get_rescue(store, ref)
        if row["status"] == "cancelled":
            raise ConflictError(f"{row['code']} is cancelled; no costs arise")
        _require_moment_order(row, at, None, "cost")
        if kind == "coal":
            if row["rescue_loco_id"] is None:
                raise ConflictError(
                    "no rescue locomotive has been dispatched to burn coal"
                )
            loco = get_locomotive(store, int(row["rescue_loco_id"]))
            if loco["kind"] != "steam":
                raise ValidationError(
                    f"rescue locomotive {loco['number']} is diesel;" " it burns no coal"
                )
        if kind == "compensation_vouchers":
            issued = _settlement(store, row)["vouchers_issued"]
            aboard = int(row["passengers_aboard"])
            if issued + int(vouchers_issued or 0) > aboard:
                raise ConflictError(
                    f"{issued} vouchers already issued to {aboard}"
                    " passengers aboard; more would compensate people"
                    " who were not on the train"
                )
        store.execute(
            "INSERT INTO rescue_costs (rescue_id, kind, amount_cents,"
            " coal_kg, crew_minutes, vouchers_issued, incurred_on,"
            " reference, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                kind,
                amount_cents,
                coal_kg,
                crew_minutes,
                vouchers_issued,
                (incurred_on or at.date()).isoformat(),
                reference.strip(),
                notes.strip(),
                now_iso(),
            ),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "cost",
            f"{kind} cost {format_money(amount_cents)} recorded",
        )
        return _finish(
            store,
            actor,
            "rescue.cost",
            int(row["id"]),
            {"code": row["code"], "kind": kind, "amount_cents": amount_cents},
            at,
        )


def close(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Close once everyone is off, the line is open and costs are in."""
    actor = require_actor(actor)
    at = _now(at)
    with store.write():
        row = get_rescue(store, ref)
        check_transition("rescue", row["status"], "closed", RESCUE_STATUSES)
        _require_moment_order(row, at, row["line_reopened_at"], "closing")
        passengers = _passengers(store, row)
        if passengers["remaining"]:
            raise ConflictError(
                f"{passengers['remaining']} passengers still aboard"
                f" {row['code']}; nobody closes a rescue with people"
                " left on the train"
            )
        if _active_authority(store, int(row["id"])) is not None:
            raise ConflictError(
                "an authority is still out; surrender it before closing"
            )
        outstanding = [
            t["code"]
            for t in _transport_rows(store, int(row["id"]))
            if t["status"] in ("booked", "arrived", "departed")
        ]
        if outstanding:
            raise ConflictError(
                "onward transport still outstanding: "
                + ", ".join(str(c) for c in outstanding)
            )
        if _settlement(store, row)["cost_rows"] == 0:
            raise ConflictError(
                f"{row['code']} has no costs recorded; settlement"
                " comes before closing, even if the answer is nil"
            )
        store.execute(
            "UPDATE rescues SET status = 'closed', closed_at = ?" " WHERE id = ?",
            (format_moment(at), row["id"]),
        )
        _log(store, int(row["id"]), at, "closed", "Rescue closed")
        return _finish(
            store, actor, "rescue.close", int(row["id"]), {"code": row["code"]}, at
        )


def cancel_rescue(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    reason: str,
    at: datetime | None = None,
) -> dict[str, Any]:
    """Stand the rescue down before dispatch: false alarm or recovery."""
    actor = require_actor(actor)
    at = _now(at)
    reason = require_text(reason, what="cancellation reason", max_len=300)
    with store.write():
        row = get_rescue(store, ref)
        check_transition("rescue", row["status"], "cancelled", RESCUE_STATUSES)
        _require_moment_order(row, at, None, "cancellation")
        authority = _active_authority(store, int(row["id"]))
        if authority is not None:
            _require_moment_order(row, at, authority["issued_at"], "cancellation")
            store.execute(
                "UPDATE rescue_authorities SET status = 'surrendered',"
                " surrendered_at = ? WHERE id = ?",
                (format_moment(at), authority["id"]),
            )
        store.execute(
            "UPDATE rescues SET status = 'cancelled', cancelled_at = ?,"
            " cancel_reason = ? WHERE id = ?",
            (format_moment(at), reason, row["id"]),
        )
        _log(
            store,
            int(row["id"]),
            at,
            "cancelled",
            f"Rescue stood down: {reason}",
        )
        return _finish(
            store,
            actor,
            "rescue.cancel",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
            at,
        )


def list_rescues(
    store: Store,
    *,
    status: str | None = None,
    cause: str | None = None,
    section_ref: str | int | None = None,
    on: date | None = None,
    now: datetime | None = None,
) -> list[dict[str, Any]]:
    now = _now(now)
    if status is not None:
        require_choice(status, tuple(RESCUE_STATUSES), "status")
    if cause is not None:
        require_choice(cause, CAUSES, "cause")
    sql = "SELECT * FROM rescues WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if cause is not None:
        sql += " AND cause = ?"
        params.append(cause)
    if section_ref is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section_ref)["id"])
    if on is not None:
        sql += " AND substr(reported_at, 1, 10) = ?"
        params.append(on.isoformat())
    sql += " ORDER BY reported_at, id"
    return [_rescue_view(store, r, now) for r in store.all(sql, tuple(params))]


def show_rescue(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_rescue(store, ref)
    view = _rescue_view(store, row, now)
    rescue_id = int(row["id"])
    view["authorities"] = [
        _authority_view(store, a, now) for a in _authorities(store, rescue_id)
    ]
    view["timeline"] = [
        {
            "at": t["at"],
            "kind": t["kind"],
            "summary": t["summary"],
            "delay_minutes": t["delay_minutes"],
            "elapsed_minutes": _minutes_between(row["reported_at"], t["at"]),
        }
        for t in _timeline_rows(store, rescue_id)
    ]
    view["detrainments"] = [
        {
            "at": d["at"],
            "passenger_count": d["passenger_count"],
            "vulnerable_count": d["vulnerable_count"],
            "method": d["method"],
            "destination": _station_code(store, d["destination_station_id"]),
            "supervised_by": _person_code(store, d["supervised_by_id"]),
            "notes": d["notes"] or None,
        }
        for d in _detrainments(store, rescue_id)
    ]
    view["welfare_checks"] = [
        {
            "at": w["at"],
            "checked_by": _person_code(store, w["checked_by_id"]),
            "passengers_present": w["passengers_present"],
            "water_provided": bool(w["water_provided"]),
            "food_provided": bool(w["food_provided"]),
            "medical_needed": bool(w["medical_needed"]),
            "notes": w["notes"] or None,
        }
        for w in _welfare_checks(store, rescue_id)
    ]
    view["transport_rows"] = [
        _transport_view(t) for t in _transport_rows(store, rescue_id)
    ]
    view["cancellations"] = [
        {
            "service": get_service(store, int(c["service_id"]))["code"],
            "service_date": get_service(store, int(c["service_id"]))["service_date"],
            "passengers_affected": c["passengers_affected"],
            "refund_liability_cents": c["refund_liability_cents"],
            "recorded_at": c["recorded_at"],
        }
        for c in _cancellation_rows(store, rescue_id)
    ]
    view["cost_rows"] = [
        {
            "kind": c["kind"],
            "amount_cents": c["amount_cents"],
            "coal_kg": c["coal_kg"],
            "crew_minutes": c["crew_minutes"],
            "vouchers_issued": c["vouchers_issued"],
            "incurred_on": c["incurred_on"],
            "reference": c["reference"] or None,
            "notes": c["notes"] or None,
        }
        for c in _cost_rows(store, rescue_id)
    ]
    view["attributed_delay_minutes"] = sum(
        int(t["delay_minutes"]) for t in _timeline_rows(store, rescue_id)
    )
    return view


def compliance(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_rescue(store, ref)
    result = _compliance(store, row, now)
    result.update(
        {
            "code": row["code"],
            "status": row["status"],
            "at": format_moment(now),
            "welfare": _welfare_state(store, row, now),
            "passengers": _passengers(store, row),
        }
    )
    return result


def settlement_summary(
    store: Store, ref: str | int, *, now: datetime | None = None
) -> dict[str, Any]:
    now = _now(now)
    row = get_rescue(store, ref)
    summary = _settlement(store, row)
    summary.update(
        {
            "code": row["code"],
            "status": row["status"],
            "delay_minutes": row["delay_minutes"],
            "at": format_moment(now),
        }
    )
    return summary


def _all_rows(store: Store) -> list[dict[str, Any]]:
    return store.all("SELECT * FROM rescues ORDER BY reported_at, id")


def due_list(store: Store, *, now: datetime | None = None) -> dict[str, Any]:
    now = _now(now)
    rows = _all_rows(store)
    live = [r for r in rows if r["status"] in RESCUE_LIVE]
    return {
        "at": format_moment(now),
        "awaiting_assessment": [
            r["code"]
            for r in live
            if r["status"] == "reported"
            and _minutes_between(r["reported_at"], now) > 30
        ],
        "welfare_overdue": [
            r["code"] for r in live if _welfare_state(store, r, now)["overdue"]
        ],
        "authority_expired": [
            r["code"]
            for r in live
            if r["status"] in ("dispatched", "coupled", "hauled_clear")
            and (
                _active_authority(store, int(r["id"])) is None
                or _moment((_active_authority(store, int(r["id"])) or {})["expires_at"])
                <= now
            )
        ],
        "authority_expiring_soon": [
            r["code"]
            for r in live
            if (authority := _active_authority(store, int(r["id"]))) is not None
            and 0 < _minutes_between(now, authority["expires_at"]) <= 30
        ],
        "transport_not_arrived": [
            t["code"]
            for r in live
            for t in _transport_rows(store, int(r["id"]))
            if t["status"] == "booked"
            and t["departs_at"] is not None
            and _moment(t["departs_at"]) <= now
        ],
        "passengers_still_aboard": [
            {
                "code": r["code"],
                "remaining": _passengers(store, r)["remaining"],
                "vulnerable_remaining": _passengers(store, r)["vulnerable_remaining"],
            }
            for r in live
            if _passengers(store, r)["remaining"] > 0
        ],
        "costs_outstanding": [
            r["code"]
            for r in rows
            if r["status"] == "line_reopened"
            and _settlement(store, r)["cost_rows"] == 0
        ],
    }


def report(store: Store, *, now: datetime | None = None) -> dict[str, Any]:
    now = _now(now)
    rows = _all_rows(store)
    views = [_rescue_view(store, r, now) for r in rows]
    by_status: dict[str, int] = {}
    by_cause: dict[str, int] = {}
    for view in views:
        by_status[str(view["status"])] = by_status.get(str(view["status"]), 0) + 1
        by_cause[str(view["cause"])] = by_cause.get(str(view["cause"]), 0) + 1
    reopened = [v for v in views if v["minutes_to_reopen"] is not None]
    settlements = [v["settlement"] for v in views]
    return {
        "at": format_moment(now),
        "rescues": len(views),
        "open": sum(1 for v in views if v["status"] in RESCUE_LIVE),
        "by_status": by_status,
        "by_cause": by_cause,
        "passengers_aboard": sum(v["passengers"]["aboard"] for v in views),
        "passengers_detrained": sum(v["passengers"]["detrained"] for v in views),
        "total_delay_minutes": sum(int(v["delay_minutes"] or 0) for v in views),
        "average_minutes_to_reopen": (
            round(
                sum(int(v["minutes_to_reopen"]) for v in reopened) / len(reopened),
                1,
            )
            if reopened
            else None
        ),
        "settlement_total_cents": sum(int(s["total_cents"]) for s in settlements),
        "refund_liability_cents": sum(
            int(s["refund_liability_cents"]) for s in settlements
        ),
        "onward_transport_cents": sum(
            int(s["onward_transport_cents"]) for s in settlements
        ),
        "vouchers_issued": sum(int(s["vouchers_issued"]) for s in settlements),
        "due": due_list(store, now=now),
    }
