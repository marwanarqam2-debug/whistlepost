"""Passenger assistance: station access profiles and booked help.

Heritage stock was not built for step-free travel, so assistance is
planned, not improvised. Each station may carry an access profile
(step-free route, boarding ramp, accessible toilet, hearing loop and
the hours it is staffed). An assistance request hangs off a real
ticket booking, names the boarding and alighting stations on that
train's route, and says what is needed: a ramp, wheelchair spaces, an
escort, large-print or hearing support, or a quiet seat away from the
locomotive.

Confirmation is where the promises are checked: a ramp or wheelchair
request can only be confirmed when both ends of the journey have a
step-free profile with a ramp, the wheelchair spaces fit the train
(two tip-up spaces per carriage in the formation), and an escort
request names an active member of staff or volunteer to meet the
train. Requests made less than two days before travel are flagged
short-notice rather than refused, because turning help away for late
booking helps nobody; the flag is what the coordinator chases.
"""

from __future__ import annotations

import sqlite3
from datetime import date
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import (
    ConflictError,
    FitnessError,
    NotFoundError,
    ValidationError,
    conflict_or_validation,
)
from .line import check_journey_stations, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .tickets import get_booking
from .trains import formation_vehicles, get_service
from .values import format_time, require_int_range, require_text

NEEDS = (
    "ramp",
    "wheelchair_space",
    "escort",
    "visual",
    "hearing",
    "quiet_seat",
)
STATUSES = (
    "requested",
    "confirmed",
    "declined",
    "completed",
    "no_show",
    "cancelled",
)
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "requested": ("confirmed", "declined", "cancelled"),
    "confirmed": ("completed", "no_show", "cancelled"),
    "declined": (),
    "completed": (),
    "no_show": (),
    "cancelled": (),
}
WHEELCHAIR_SPACES_PER_CARRIAGE = 2
SHORT_NOTICE_DAYS = 2
_RAMP_NEEDS = ("ramp", "wheelchair_space")


def get_request(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "assistance_requests",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such assistance request: {ref!r}")
    return row


def _profile_row(store: Store, station_id: int) -> dict[str, Any] | None:
    return store.one("SELECT * FROM station_access WHERE station_id = ?", (station_id,))


def _profile_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    return {
        "station": get_station(store, int(row["station_id"]))["code"],
        "step_free": bool(row["step_free"]),
        "boarding_ramp": bool(row["boarding_ramp"]),
        "accessible_toilet": bool(row["accessible_toilet"]),
        "hearing_loop": bool(row["hearing_loop"]),
        "staffed_from": (
            format_time(int(row["staffed_from_min"]))
            if row["staffed_from_min"] is not None
            else None
        ),
        "staffed_to": (
            format_time(int(row["staffed_to_min"]))
            if row["staffed_to_min"] is not None
            else None
        ),
        "notes": row["notes"] or None,
    }


def set_station_access(
    store: Store,
    actor: str | None,
    station_ref: str | int,
    *,
    step_free: bool = False,
    boarding_ramp: bool = False,
    accessible_toilet: bool = False,
    hearing_loop: bool = False,
    staffed_from_min: int | None = None,
    staffed_to_min: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Create or replace a station's access profile."""
    actor = require_actor(actor)
    if (staffed_from_min is None) != (staffed_to_min is None):
        raise ValidationError("staffed hours need both a start and an end")
    if staffed_from_min is not None and staffed_to_min is not None:
        require_int_range(staffed_from_min, what="staffed from", low=0, high=1439)
        require_int_range(staffed_to_min, what="staffed to", low=0, high=1439)
        if staffed_to_min <= staffed_from_min:
            raise ValidationError("staffed hours must end after they start")
    if boarding_ramp and not step_free:
        raise ValidationError(
            "a boarding ramp without a step-free route to the platform"
            " does not make the station step-free; record both or neither"
        )
    with store.write():
        station = get_station(store, station_ref)
        if station["status"] == "closed":
            raise ConflictError(f"station {station['code']} is closed")
        store.execute(
            "INSERT INTO station_access (station_id, step_free,"
            " boarding_ramp, accessible_toilet, hearing_loop,"
            " staffed_from_min, staffed_to_min, notes, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(station_id) DO UPDATE SET"
            " step_free = excluded.step_free,"
            " boarding_ramp = excluded.boarding_ramp,"
            " accessible_toilet = excluded.accessible_toilet,"
            " hearing_loop = excluded.hearing_loop,"
            " staffed_from_min = excluded.staffed_from_min,"
            " staffed_to_min = excluded.staffed_to_min,"
            " notes = excluded.notes, updated_at = excluded.updated_at",
            (
                station["id"],
                int(step_free),
                int(boarding_ramp),
                int(accessible_toilet),
                int(hearing_loop),
                staffed_from_min,
                staffed_to_min,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "assistance.profile",
            "station",
            int(station["id"]),
            {"station": station["code"], "step_free": step_free},
        )
        row = _profile_row(store, int(station["id"]))
        if row is None:  # pragma: no cover - just inserted above
            raise ConflictError(f"access profile for {station['code']} vanished")
        return _profile_view(store, row)


def list_station_access(store: Store) -> list[dict[str, Any]]:
    rows = store.all(
        "SELECT a.* FROM station_access a"
        " JOIN stations s ON s.id = a.station_id ORDER BY s.milepost_m"
    )
    return [_profile_view(store, row) for row in rows]


def wheelchair_capacity(store: Store, service: dict[str, Any]) -> int:
    """Tip-up wheelchair spaces on the train's formation."""
    vehicles = formation_vehicles(store, int(service["formation_id"]))
    carriages = sum(1 for v in vehicles if v["kind"] == "carriage")
    return carriages * WHEELCHAIR_SPACES_PER_CARRIAGE


def _spaces_taken(
    store: Store, service_id: int, *, exclude_id: int | None = None
) -> int:
    row = store.one(
        "SELECT COALESCE(SUM(r.wheelchair_spaces), 0) AS n"
        " FROM assistance_requests r JOIN bookings b ON b.id = r.booking_id"
        " WHERE b.service_id = ? AND r.status = 'confirmed'"
        " AND (? IS NULL OR r.id <> ?)",
        (service_id, exclude_id, exclude_id),
    )
    return int(row["n"]) if row else 0


def _problems(
    store: Store,
    *,
    booking: dict[str, Any],
    service: dict[str, Any],
    board: dict[str, Any],
    alight: dict[str, Any],
    need: str,
    wheelchair_spaces: int,
    assigned: dict[str, Any] | None,
    exclude_id: int | None = None,
) -> list[str]:
    """Every reason this request cannot be confirmed as it stands."""
    problems: list[str] = []
    if booking["status"] == "cancelled":
        problems.append(f"booking {booking['reference']} is cancelled")
    if service["status"] in ("cancelled", "completed"):
        problems.append(
            f"service {service['code']} on {service['service_date']}"
            f" is {service['status']}"
        )
    if need in _RAMP_NEEDS:
        for station, label in ((board, "boarding"), (alight, "alighting")):
            profile = _profile_row(store, int(station["id"]))
            if profile is None:
                problems.append(
                    f"no access profile recorded for {label} station"
                    f" {station['code']}"
                )
            elif not profile["step_free"] or not profile["boarding_ramp"]:
                problems.append(
                    f"{label} station {station['code']} has no step-free"
                    " route with a boarding ramp"
                )
    if need == "hearing":
        profile = _profile_row(store, int(board["id"]))
        if profile is None or not profile["hearing_loop"]:
            problems.append(f"boarding station {board['code']} has no hearing loop")
    if wheelchair_spaces:
        capacity = wheelchair_capacity(store, service)
        taken = _spaces_taken(store, int(service["id"]), exclude_id=exclude_id)
        if taken + wheelchair_spaces > capacity:
            problems.append(
                f"only {capacity - taken} of {capacity} wheelchair spaces"
                f" remain on {service['code']}"
            )
    if need == "escort":
        if assigned is None:
            problems.append("an escort request must name who meets the train")
        elif assigned["status"] != "active":
            problems.append(
                f"{assigned['code']} is {assigned['status']};"
                " only active people meet trains"
            )
    elif assigned is not None and assigned["status"] != "active":
        problems.append(f"{assigned['code']} is {assigned['status']}")
    return problems


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    booking = get_booking(store, int(row["booking_id"]))
    service = get_service(store, int(booking["service_id"]))
    requested = date.fromisoformat(row["requested_on"])
    travel = date.fromisoformat(service["service_date"])
    return {
        "id": row["id"],
        "code": row["code"],
        "booking": booking["reference"],
        "service": service["code"],
        "service_date": service["service_date"],
        "passenger_name": row["passenger_name"],
        "board_station": get_station(store, int(row["board_station_id"]))["code"],
        "alight_station": get_station(store, int(row["alight_station_id"]))["code"],
        "need": row["need"],
        "wheelchair_spaces": row["wheelchair_spaces"],
        "companions": row["companions"],
        "meet_minutes_before": row["meet_minutes_before"],
        "assigned": (
            get_person(store, int(row["assigned_person_id"]))["code"]
            if row["assigned_person_id"] is not None
            else None
        ),
        "status": row["status"],
        "requested_on": row["requested_on"],
        "short_notice": (travel - requested).days < SHORT_NOTICE_DAYS,
        "decision_reason": row["decision_reason"] or None,
        "notes": row["notes"] or None,
    }


def check_request(
    store: Store,
    *,
    booking_ref: str | int,
    board_station: str | int,
    alight_station: str | int,
    need: str,
    wheelchair_spaces: int = 0,
    assigned_ref: str | int | None = None,
) -> dict[str, Any]:
    """Quote confirmability without writing anything."""
    if need not in NEEDS:
        raise ValidationError(f"need must be one of {NEEDS}: {need!r}")
    booking = get_booking(store, booking_ref)
    service = get_service(store, int(booking["service_id"]))
    board = get_station(store, board_station)
    alight = get_station(store, alight_station)
    problems = check_journey_stations(store, service, board, alight)
    assigned = get_person(store, assigned_ref) if assigned_ref else None
    problems += _problems(
        store,
        booking=booking,
        service=service,
        board=board,
        alight=alight,
        need=need,
        wheelchair_spaces=wheelchair_spaces,
        assigned=assigned,
    )
    return {
        "booking": booking["reference"],
        "service": service["code"],
        "service_date": service["service_date"],
        "need": need,
        "wheelchair_capacity": wheelchair_capacity(store, service),
        "wheelchair_taken": _spaces_taken(store, int(service["id"])),
        "confirmable": not problems,
        "problems": problems,
    }


def request_assistance(
    store: Store,
    actor: str | None,
    *,
    booking_ref: str | int,
    passenger_name: str,
    board_station: str | int,
    alight_station: str | int,
    need: str,
    wheelchair_spaces: int = 0,
    companions: int = 0,
    meet_minutes_before: int = 20,
    assigned_ref: str | int | None = None,
    requested_on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if need not in NEEDS:
        raise ValidationError(f"need must be one of {NEEDS}: {need!r}")
    passenger_name = require_text(passenger_name, what="passenger name", max_len=120)
    require_int_range(wheelchair_spaces, what="wheelchair spaces", low=0, high=8)
    require_int_range(companions, what="companions", low=0, high=50)
    require_int_range(meet_minutes_before, what="meet minutes before", low=5, high=90)
    if need == "wheelchair_space" and wheelchair_spaces < 1:
        raise ValidationError("a wheelchair-space request needs at least 1 space")
    if need != "wheelchair_space" and wheelchair_spaces:
        raise ValidationError("wheelchair spaces belong on a wheelchair_space request")
    requested_on = requested_on or date.today()
    with store.write():
        booking = get_booking(store, booking_ref)
        service = get_service(store, int(booking["service_id"]))
        if booking["status"] == "cancelled":
            raise ConflictError(f"booking {booking['reference']} is cancelled")
        if service["status"] in ("cancelled", "completed"):
            raise ConflictError(f"service {service['code']} is {service['status']}")
        travel = date.fromisoformat(service["service_date"])
        if requested_on > travel:
            raise ValidationError(
                f"assistance requested {requested_on.isoformat()} after"
                f" travel on {travel.isoformat()}"
            )
        if companions >= int(booking["party_size"]):
            raise ValidationError(
                f"{companions} companions cannot travel inside a party"
                f" of {booking['party_size']}"
            )
        board = get_station(store, board_station)
        alight = get_station(store, alight_station)
        problems = check_journey_stations(store, service, board, alight)
        if problems:
            raise ValidationError("; ".join(problems))
        live = store.one(
            "SELECT code FROM assistance_requests WHERE booking_id = ?"
            " AND need = ? AND status IN ('requested', 'confirmed')",
            (booking["id"], need),
        )
        if live is not None:
            raise ConflictError(
                f"booking {booking['reference']} already has live"
                f" {need} request {live['code']}"
            )
        assigned = get_person(store, assigned_ref) if assigned_ref else None
        code = next_code(store, "assistance_requests", "AST")
        try:
            request_id = store.execute(
                "INSERT INTO assistance_requests (code, booking_id,"
                " passenger_name, board_station_id, alight_station_id,"
                " need, wheelchair_spaces, companions, meet_minutes_before,"
                " assigned_person_id, requested_on, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    booking["id"],
                    passenger_name,
                    board["id"],
                    alight["id"],
                    need,
                    wheelchair_spaces,
                    companions,
                    meet_minutes_before,
                    assigned["id"] if assigned else None,
                    requested_on.isoformat(),
                    notes.strip(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"assistance request code already exists: {code}"
            ) from exc
        store.audit(
            actor,
            "assistance.request",
            "assistance_request",
            request_id,
            {"code": code, "need": need, "booking": booking["reference"]},
        )
        return _view(store, get_request(store, request_id))


def list_requests(
    store: Store,
    *,
    status: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"unknown assistance status: {status!r}")
    sql = (
        "SELECT r.* FROM assistance_requests r"
        " JOIN bookings b ON b.id = r.booking_id"
        " JOIN services s ON s.id = b.service_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if status is not None:
        sql += " AND r.status = ?"
        params.append(status)
    if on is not None:
        sql += " AND s.service_date = ?"
        params.append(on.isoformat())
    sql += " ORDER BY s.service_date, s.depart_min, r.code"
    return [_view(store, row) for row in store.all(sql, tuple(params))]


def show_request(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_request(store, ref))


def assign_request(
    store: Store, actor: str | None, ref: str | int, person_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_request(store, ref)
        if row["status"] not in ("requested", "confirmed"):
            raise ConflictError(
                f"request {row['code']} is {row['status']}; nobody to assign"
            )
        person = get_person(store, person_ref)
        if person["status"] != "active":
            raise ConflictError(f"{person['code']} is {person['status']}")
        store.execute(
            "UPDATE assistance_requests SET assigned_person_id = ? WHERE id = ?",
            (person["id"], row["id"]),
        )
        store.audit(
            actor,
            "assistance.assign",
            "assistance_request",
            int(row["id"]),
            {"code": row["code"], "assigned": person["code"]},
        )
        return _view(store, get_request(store, int(row["id"])))


def decide_request(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    confirm: bool,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Confirm (checking every promise) or decline with a reason."""
    actor = require_actor(actor)
    on = on or date.today()
    target = "confirmed" if confirm else "declined"
    if not confirm:
        reason = require_text(reason, what="decline reason", max_len=300)
    with store.write():
        row = get_request(store, ref)
        check_transition("assistance request", row["status"], target, _TRANSITIONS)
        booking = get_booking(store, int(row["booking_id"]))
        service = get_service(store, int(booking["service_id"]))
        if confirm:
            problems = _problems(
                store,
                booking=booking,
                service=service,
                board=get_station(store, int(row["board_station_id"])),
                alight=get_station(store, int(row["alight_station_id"])),
                need=row["need"],
                wheelchair_spaces=int(row["wheelchair_spaces"]),
                assigned=(
                    get_person(store, int(row["assigned_person_id"]))
                    if row["assigned_person_id"] is not None
                    else None
                ),
                exclude_id=int(row["id"]),
            )
            if problems:
                raise FitnessError(
                    f"cannot confirm {row['code']}: " + "; ".join(problems)
                )
        store.execute(
            "UPDATE assistance_requests SET status = ?, decided_on = ?,"
            " decision_reason = ? WHERE id = ?",
            (target, on.isoformat(), reason.strip(), row["id"]),
        )
        store.audit(
            actor,
            f"assistance.{target}",
            "assistance_request",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _view(store, get_request(store, int(row["id"])))


def close_request(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    outcome: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Complete, no-show or cancel a request."""
    actor = require_actor(actor)
    if outcome not in ("completed", "no_show", "cancelled"):
        raise ValidationError(f"unknown assistance outcome: {outcome!r}")
    on = on or date.today()
    with store.write():
        row = get_request(store, ref)
        check_transition("assistance request", row["status"], outcome, _TRANSITIONS)
        booking = get_booking(store, int(row["booking_id"]))
        service = get_service(store, int(booking["service_id"]))
        travel = date.fromisoformat(service["service_date"])
        if outcome in ("completed", "no_show") and on < travel:
            raise ValidationError(
                f"the train runs {travel.isoformat()};"
                f" it cannot be {outcome} on {on.isoformat()}"
            )
        store.execute(
            "UPDATE assistance_requests SET status = ?, closed_on = ?" " WHERE id = ?",
            (outcome, on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            f"assistance.{outcome}",
            "assistance_request",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _view(store, get_request(store, int(row["id"])))


def due_requests(store: Store, *, on: date) -> dict[str, Any]:
    """The coordinator's list for a day: unconfirmed first."""
    rows = list_requests(store, on=on)
    live = [r for r in rows if r["status"] in ("requested", "confirmed")]
    return {
        "on": on.isoformat(),
        "awaiting_decision": [r for r in live if r["status"] == "requested"],
        "confirmed": [r for r in live if r["status"] == "confirmed"],
        "short_notice": [r for r in live if r["short_notice"]],
    }


def assistance_report(
    store: Store, *, from_date: date, to_date: date
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end precedes its start")
    rows = store.all(
        "SELECT r.* FROM assistance_requests r"
        " JOIN bookings b ON b.id = r.booking_id"
        " JOIN services s ON s.id = b.service_id"
        " WHERE s.service_date BETWEEN ? AND ? ORDER BY r.code",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_need: dict[str, int] = {need: 0 for need in NEEDS}
    by_status: dict[str, int] = {status: 0 for status in STATUSES}
    short_notice = 0
    spaces = 0
    for row in rows:
        by_need[row["need"]] += 1
        by_status[row["status"]] += 1
        spaces += int(row["wheelchair_spaces"])
        if _view(store, row)["short_notice"]:
            short_notice += 1
    decided = by_status["confirmed"] + by_status["completed"]
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "requests": len(rows),
        "by_need": [{"need": need, "requests": by_need[need]} for need in NEEDS],
        "by_status": [
            {"status": status, "requests": by_status[status]} for status in STATUSES
        ],
        "wheelchair_spaces": spaces,
        "short_notice": short_notice,
        "fulfilled": by_status["completed"],
        "declined": by_status["declined"],
        "confirmed_or_done": decided,
    }
