"""Drone flights over and beside the line: filming, inspection, survey.

A pilot is a person on the railway's books holding an in-date
``drone_pilot`` competency -- checked at registration, again for the
flight date at request, and again at approval, because a certificate
can lapse between the three.  Commercial pilots carry insurance
whose expiry must cover the flight date (renewals extend, never
shorten) and charge a fee for filming; a volunteer flies for the
railway and charges none.  Money is integer cents.

Every flight is tied to one place -- a station or a line section --
with a date, a window inside the stated operating hours (06:00 to
21:00), a maximum altitude and a closest approach to the line.  The
purpose sets the envelope: filming keeps 30m from the line and no
higher than 120m, inspection may come to 5m but no higher than 60m,
survey sits between.  No flight is granted while a train is
timetabled through the place: a live service whose route covers the
station or section refuses any window overlapping it, with a
fifteen-minute buffer either side, so filming is of infrastructure
and stationary stock or on possession days.  Flights over
neighbouring land need the landowner's consent on file.  One pilot
cannot be in two places and two drones cannot share one place, so
overlapping requested or approved flights clash either way.

The machine is requested -> approved -> flown, with rejected and
cancelled as the exits.  Only a station master may approve or
reject, and never their own flight; approval re-runs every check
the request ran.  A flown flight records its outcome and may link
the incident it caused, if it happened that day at that place.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_competency
from .errors import ConflictError, NotFoundError, ValidationError
from .incidents import get_incident
from .line import get_section, get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, next_code, now_iso
from .values import format_time, require_choice, require_int_range, require_text

PURPOSES = ("filming", "inspection", "survey")
# purpose -> (max altitude m, min distance from line m, max minutes)
PURPOSE_LIMITS = {
    "filming": (120, 30, 120),
    "inspection": (60, 5, 90),
    "survey": (120, 15, 180),
}
PILOT_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
FLIGHT_STATUSES: dict[str, tuple[str, ...]] = {
    "requested": ("approved", "rejected", "cancelled"),
    "approved": ("flown", "cancelled"),
    "rejected": (),
    "flown": (),
    "cancelled": (),
}
OPERATING_START_MIN, OPERATING_END_MIN = 6 * 60, 21 * 60
SERVICE_BUFFER_MIN = 15
COMPETENCY_ROLE, APPROVER_ROLE = "drone_pilot", "station_master"


def get_pilot(store: Store, ref: str | int) -> dict[str, Any]:
    """A pilot by pilot code, row id, or the person's own code."""
    row = lookup_code_or_id(
        store, "drone_pilots", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None and isinstance(ref, str):
        row = store.one(
            "SELECT dp.* FROM drone_pilots dp JOIN people p"
            " ON p.id = dp.person_id WHERE p.code = ?",
            (ref.strip().upper(),),
        )
    if row is None:
        raise NotFoundError(f"no such drone pilot: {ref!r}")
    return row


def get_flight(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "drone_flights", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such drone flight: {ref!r}")
    return row


def _pilot_view(store: Store, row: dict[str, Any], on: date) -> dict[str, Any]:
    person = get_person(store, int(row["person_id"]))
    comp = store.one(
        "SELECT expires_on FROM competencies" " WHERE person_id = ? AND role = ?",
        (row["person_id"], COMPETENCY_ROLE),
    )
    expiry = str(comp["expires_on"]) if comp else None
    counts = store.all(
        "SELECT status, COUNT(*) AS n FROM drone_flights"
        " WHERE pilot_id = ? GROUP BY status",
        (row["id"],),
    )
    upcoming = store.one(
        "SELECT code, flight_date, start_min FROM drone_flights"
        " WHERE pilot_id = ? AND status = 'approved' AND flight_date >= ?"
        " ORDER BY flight_date, start_min",
        (row["id"], on.isoformat()),
    )
    insurance = row["insurance_expires_on"]
    return {
        "id": row["id"],
        "code": row["code"],
        "person": person["code"],
        "name": person["name"],
        "operator_ref": row["operator_ref"],
        "commercial": bool(row["commercial"]),
        "insurance_ref": row["insurance_ref"],
        "insurance_expires_on": insurance,
        "insurance_valid": insurance is not None and str(insurance) >= on.isoformat(),
        "competency_expires_on": expiry,
        "competency_valid": expiry is not None and expiry >= on.isoformat(),
        "status": row["status"],
        "registered_on": row["registered_on"],
        "flights": {str(c["status"]): int(c["n"]) for c in counts},
        "next_flight": (
            {
                "code": upcoming["code"],
                "flight_date": upcoming["flight_date"],
                "start": format_time(int(upcoming["start_min"])),
            }
            if upcoming
            else None
        ),
    }


def _place(store: Store, station_id: Any, section_id: Any) -> tuple[str, int, int]:
    """(code, low milepost m, high milepost m) for a flight's place."""
    if station_id is not None:
        station = get_station(store, int(station_id))
        milepost = int(station["milepost_m"])
        return str(station["code"]), milepost, milepost
    section = get_section(store, int(section_id))
    a = get_station(store, int(section["from_station_id"]))
    b = get_station(store, int(section["to_station_id"]))
    lo, hi = sorted((int(a["milepost_m"]), int(b["milepost_m"])))
    return str(section["code"]), lo, hi


def _flight_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    pilot = get_pilot(store, int(row["pilot_id"]))
    place, _, _ = _place(store, row["station_id"], row["section_id"])
    return {
        "id": row["id"],
        "code": row["code"],
        "pilot": pilot["code"],
        "pilot_person": get_person(store, int(pilot["person_id"]))["code"],
        "purpose": row["purpose"],
        "station": place if row["station_id"] is not None else None,
        "section": place if row["section_id"] is not None else None,
        "flight_date": row["flight_date"],
        "start": format_time(int(row["start_min"])),
        "end": format_time(int(row["end_min"])),
        "start_min": row["start_min"],
        "end_min": row["end_min"],
        "minutes": int(row["end_min"]) - int(row["start_min"]),
        "max_altitude_m": row["max_altitude_m"],
        "min_distance_m": row["min_distance_m"],
        "over_neighbouring_land": bool(row["over_neighbouring_land"]),
        "landowner_consent": bool(row["landowner_consent"]),
        "consent_ref": row["consent_ref"],
        "fee_cents": row["fee_cents"],
        "status": row["status"],
        "approver": (
            get_person(store, int(row["approver_id"]))["code"]
            if row["approver_id"] is not None
            else None
        ),
        "decided_on": row["decided_on"],
        "decision_note": row["decision_note"],
        "flown_on": row["flown_on"],
        "outcome_note": row["outcome_note"],
        "cancel_reason": row["cancel_reason"],
        "incident": (
            get_incident(store, int(row["incident_id"]))["code"]
            if row["incident_id"] is not None
            else None
        ),
    }


def register_pilot(
    store: Store,
    actor: str | None,
    person_ref: str | int,
    *,
    operator_ref: str,
    commercial: bool = False,
    insurance_ref: str = "",
    insurance_expires_on: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    operator_ref = require_text(operator_ref, what="operator reference", max_len=60)
    insurance_ref = insurance_ref.strip()[:60]
    if insurance_expires_on is not None and insurance_expires_on < on:
        raise ValidationError("insurance expiry is already past")
    if commercial and not (insurance_ref and insurance_expires_on):
        raise ValidationError(
            "a commercial pilot needs an insurance"
            " certificate reference and its expiry"
        )
    with store.write():
        person = get_person(store, person_ref)
        require_competency(store, person, COMPETENCY_ROLE, on)
        existing = store.one(
            "SELECT code FROM drone_pilots WHERE person_id = ?", (person["id"],)
        )
        if existing is not None:
            raise ConflictError(
                f"{person['code']} is already registered"
                f" as pilot {existing['code']}"
            )
        code = next_code(store, "drone_pilots", "DRP")
        pilot_id = store.execute(
            "INSERT INTO drone_pilots (code, person_id, operator_ref,"
            " commercial, insurance_ref, insurance_expires_on, status,"
            " registered_on, created_at) VALUES (?, ?, ?, ?, ?, ?,"
            " 'active', ?, ?)",
            (
                code,
                person["id"],
                operator_ref,
                int(commercial),
                insurance_ref,
                insurance_expires_on.isoformat() if insurance_expires_on else None,
                on.isoformat(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "drones.pilot.register",
            "drone_pilot",
            pilot_id,
            {"code": code, "person": person["code"], "commercial": commercial},
        )
        return _pilot_view(store, get_pilot(store, pilot_id), on)


def renew_insurance(
    store: Store,
    actor: str | None,
    pilot_ref: str | int,
    *,
    insurance_ref: str,
    expires_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    insurance_ref = require_text(insurance_ref, what="insurance reference", max_len=60)
    if expires_on < on:
        raise ValidationError("new insurance must be in date today")
    with store.write():
        pilot = get_pilot(store, pilot_ref)
        if pilot["status"] == "retired":
            raise ConflictError(f"pilot {pilot['code']} is retired")
        current = pilot["insurance_expires_on"]
        if current is not None and expires_on.isoformat() <= str(current):
            raise ValidationError(
                f"{pilot['code']} is insured until {current};"
                " a renewal must extend it"
            )
        store.execute(
            "UPDATE drone_pilots SET insurance_ref = ?,"
            " insurance_expires_on = ? WHERE id = ?",
            (insurance_ref, expires_on.isoformat(), pilot["id"]),
        )
        store.audit(
            actor,
            "drones.pilot.insurance",
            "drone_pilot",
            int(pilot["id"]),
            {"code": pilot["code"], "expires_on": expires_on.isoformat()},
        )
        return _pilot_view(store, get_pilot(store, int(pilot["id"])), on)


def set_pilot_status(
    store: Store,
    actor: str | None,
    pilot_ref: str | int,
    status: str,
    *,
    reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="status reason", max_len=300)
    with store.write():
        pilot = get_pilot(store, pilot_ref)
        check_transition("drone pilot", str(pilot["status"]), status, PILOT_STATUSES)
        if status != "active":
            live = store.all(
                "SELECT code, flight_date FROM drone_flights WHERE pilot_id = ?"
                " AND status IN ('requested', 'approved') AND flight_date >= ?"
                " ORDER BY flight_date, start_min",
                (pilot["id"], on.isoformat()),
            )
            if live:
                flights = ", ".join(f"{f['code']} on {f['flight_date']}" for f in live)
                raise ConflictError(
                    f"{pilot['code']} still has live flights:"
                    f" {flights}; settle them first"
                )
        store.execute(
            "UPDATE drone_pilots SET status = ? WHERE id = ?", (status, pilot["id"])
        )
        store.audit(
            actor,
            "drones.pilot.status",
            "drone_pilot",
            int(pilot["id"]),
            {"code": pilot["code"], "status": status, "reason": reason},
        )
        return _pilot_view(store, get_pilot(store, int(pilot["id"])), on)


def _check_flight_rules(
    store: Store,
    pilot: dict[str, Any],
    *,
    station_id: int | None,
    section_id: int | None,
    lo_m: int,
    hi_m: int,
    flight_date: date,
    start_min: int,
    end_min: int,
    exclude_id: int | None = None,
) -> None:
    """Pilot currency, timetable and airspace: request runs these,
    approval runs them again."""
    if pilot["status"] != "active":
        raise ConflictError(f"pilot {pilot['code']} is {pilot['status']}")
    person = get_person(store, int(pilot["person_id"]))
    require_competency(store, person, COMPETENCY_ROLE, flight_date)
    if pilot["commercial"]:
        expiry = pilot["insurance_expires_on"]
        if expiry is None or str(expiry) < flight_date.isoformat():
            raise ConflictError(
                f"commercial pilot {pilot['code']}'s insurance does not"
                f" cover {flight_date.isoformat()} (expires {expiry})"
            )
    services = store.all(
        "SELECT s.code AS code, s.depart_min AS depart_min,"
        " s.arrive_min AS arrive_min, a.milepost_m AS a_m,"
        " b.milepost_m AS b_m FROM services s"
        " JOIN stations a ON a.id = s.from_station_id"
        " JOIN stations b ON b.id = s.to_station_id"
        " WHERE s.service_date = ? AND s.status IN ('planned', 'confirmed')"
        " AND s.depart_min < ? AND s.arrive_min > ?",
        (
            flight_date.isoformat(),
            end_min + SERVICE_BUFFER_MIN,
            start_min - SERVICE_BUFFER_MIN,
        ),
    )
    for row in services:
        svc_lo, svc_hi = sorted((int(row["a_m"]), int(row["b_m"])))
        if svc_lo <= hi_m and lo_m <= svc_hi:
            raise ConflictError(
                f"service {row['code']} runs"
                f" {format_time(int(row['depart_min']))}-"
                f"{format_time(int(row['arrive_min']))} through the flight"
                f" place on {flight_date.isoformat()}; no drone flies"
                f" within {SERVICE_BUFFER_MIN} minutes of a train"
            )
    clashes = store.all(
        "SELECT code, pilot_id, station_id, section_id FROM drone_flights"
        " WHERE flight_date = ? AND status IN ('requested', 'approved')"
        " AND start_min < ? AND end_min > ? AND id <> ?",
        (flight_date.isoformat(), end_min, start_min, exclude_id or -1),
    )
    for row in clashes:
        if int(row["pilot_id"]) == int(pilot["id"]):
            raise ConflictError(
                f"pilot already has flight {row['code']}" " overlapping that window"
            )
        if (station_id is not None and row["station_id"] == station_id) or (
            section_id is not None and row["section_id"] == section_id
        ):
            raise ConflictError(
                f"flight {row['code']} already holds that" " airspace in that window"
            )


def request_flight(
    store: Store,
    actor: str | None,
    *,
    pilot_ref: str | int,
    purpose: str,
    flight_date: date,
    start_min: int,
    end_min: int,
    max_altitude_m: int,
    min_distance_m: int,
    station_ref: str | int | None = None,
    section_ref: str | int | None = None,
    over_neighbouring_land: bool = False,
    landowner_consent: bool = False,
    consent_ref: str = "",
    fee_cents: int = 0,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    purpose = require_choice(purpose, PURPOSES, "purpose")
    require_int_range(start_min, what="start", low=0, high=1439)
    require_int_range(end_min, what="end", low=0, high=1439)
    require_int_range(max_altitude_m, what="max altitude", low=1, high=120)
    require_int_range(min_distance_m, what="min distance", low=0, high=1000)
    require_int_range(fee_cents, what="fee", low=0, high=10**12)
    if (station_ref is None) == (section_ref is None):
        raise ValidationError(
            "a flight is at a station or on a section," " one of them"
        )
    if end_min <= start_min:
        raise ValidationError("a flight must end after it starts")
    if start_min < OPERATING_START_MIN or end_min > OPERATING_END_MIN:
        raise ValidationError(
            "flights keep operating hours"
            f" {format_time(OPERATING_START_MIN)}-"
            f"{format_time(OPERATING_END_MIN)}"
        )
    if flight_date < on:
        raise ValidationError("a flight cannot be requested for a past date")
    max_alt, min_dist, max_minutes = PURPOSE_LIMITS[purpose]
    if max_altitude_m > max_alt:
        raise ValidationError(
            f"{purpose} flies no higher than {max_alt}m," f" not {max_altitude_m}m"
        )
    if min_distance_m < min_dist:
        raise ValidationError(
            f"{purpose} keeps at least {min_dist}m from"
            f" the line, not {min_distance_m}m"
        )
    if end_min - start_min > max_minutes:
        raise ValidationError(
            f"a {purpose} flight lasts at most" f" {max_minutes} minutes"
        )
    consent_ref = consent_ref.strip()[:120]
    if over_neighbouring_land and not (landowner_consent and consent_ref):
        raise ValidationError(
            "flight over neighbouring land needs the"
            " landowner's consent and its reference"
        )
    with store.write():
        pilot = get_pilot(store, pilot_ref)
        station_id = section_id = None
        if station_ref is not None:
            station = get_station(store, station_ref)
            if station["status"] == "closed":
                raise ConflictError(f"station {station['code']} is closed")
            station_id = int(station["id"])
        else:
            section = get_section(store, section_ref)  # type: ignore[arg-type]
            if section["status"] == "closed":
                raise ConflictError(f"section {section['code']} is closed")
            section_id = int(section["id"])
        if fee_cents and not pilot["commercial"]:
            raise ValidationError("only a commercial pilot charges a fee")
        if purpose == "filming" and pilot["commercial"] and not fee_cents:
            raise ValidationError("commercial filming carries a fee")
        _, lo_m, hi_m = _place(store, station_id, section_id)
        _check_flight_rules(
            store,
            pilot,
            station_id=station_id,
            section_id=section_id,
            lo_m=lo_m,
            hi_m=hi_m,
            flight_date=flight_date,
            start_min=start_min,
            end_min=end_min,
        )
        code = next_code(store, "drone_flights", "DRF")
        flight_id = store.execute(
            "INSERT INTO drone_flights (code, pilot_id, purpose, station_id,"
            " section_id, flight_date, start_min, end_min, max_altitude_m,"
            " min_distance_m, over_neighbouring_land, landowner_consent,"
            " consent_ref, fee_cents, status, created_at) VALUES"
            " (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'requested', ?)",
            (
                code,
                pilot["id"],
                purpose,
                station_id,
                section_id,
                flight_date.isoformat(),
                start_min,
                end_min,
                max_altitude_m,
                min_distance_m,
                int(over_neighbouring_land),
                int(landowner_consent),
                consent_ref,
                fee_cents,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "drones.flight.request",
            "drone_flight",
            flight_id,
            {"code": code, "pilot": pilot["code"], "purpose": purpose},
        )
        return _flight_view(store, get_flight(store, flight_id))


def _check_approver(
    store: Store, flight: dict[str, Any], approver_ref: str | int, on: date
) -> dict[str, Any]:
    approver = get_person(store, approver_ref)
    pilot = get_pilot(store, int(flight["pilot_id"]))
    if int(approver["id"]) == int(pilot["person_id"]):
        raise ConflictError("a pilot cannot decide their own flight")
    require_competency(store, approver, APPROVER_ROLE, on)
    return approver


def approve_flight(
    store: Store,
    actor: str | None,
    flight_ref: str | int,
    *,
    approver_ref: str | int,
    note: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        flight = get_flight(store, flight_ref)
        check_transition(
            "drone flight", str(flight["status"]), "approved", FLIGHT_STATUSES
        )
        flight_date = date.fromisoformat(str(flight["flight_date"]))
        if on > flight_date:
            raise ConflictError(
                f"{flight['code']} was for"
                f" {flight['flight_date']}; too late"
                " to approve it"
            )
        approver = _check_approver(store, flight, approver_ref, on)
        pilot = get_pilot(store, int(flight["pilot_id"]))
        _, lo_m, hi_m = _place(store, flight["station_id"], flight["section_id"])
        _check_flight_rules(
            store,
            pilot,
            station_id=flight["station_id"],
            section_id=flight["section_id"],
            lo_m=lo_m,
            hi_m=hi_m,
            flight_date=flight_date,
            start_min=int(flight["start_min"]),
            end_min=int(flight["end_min"]),
            exclude_id=int(flight["id"]),
        )
        store.execute(
            "UPDATE drone_flights SET status = 'approved',"
            " approver_id = ?, decided_on = ?, decision_note = ?"
            " WHERE id = ?",
            (approver["id"], on.isoformat(), note.strip()[:300], flight["id"]),
        )
        store.audit(
            actor,
            "drones.flight.approve",
            "drone_flight",
            int(flight["id"]),
            {"code": flight["code"], "approver": approver["code"]},
        )
        return _flight_view(store, get_flight(store, int(flight["id"])))


def reject_flight(
    store: Store,
    actor: str | None,
    flight_ref: str | int,
    *,
    approver_ref: str | int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="rejection reason", max_len=300)
    with store.write():
        flight = get_flight(store, flight_ref)
        check_transition(
            "drone flight", str(flight["status"]), "rejected", FLIGHT_STATUSES
        )
        approver = _check_approver(store, flight, approver_ref, on)
        store.execute(
            "UPDATE drone_flights SET status = 'rejected',"
            " approver_id = ?, decided_on = ?, decision_note = ?"
            " WHERE id = ?",
            (approver["id"], on.isoformat(), reason, flight["id"]),
        )
        store.audit(
            actor,
            "drones.flight.reject",
            "drone_flight",
            int(flight["id"]),
            {"code": flight["code"], "approver": approver["code"]},
        )
        return _flight_view(store, get_flight(store, int(flight["id"])))


def cancel_flight(
    store: Store,
    actor: str | None,
    flight_ref: str | int,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    reason = require_text(reason, what="cancellation reason", max_len=300)
    with store.write():
        flight = get_flight(store, flight_ref)
        check_transition(
            "drone flight", str(flight["status"]), "cancelled", FLIGHT_STATUSES
        )
        store.execute(
            "UPDATE drone_flights SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, flight["id"]),
        )
        store.audit(
            actor,
            "drones.flight.cancel",
            "drone_flight",
            int(flight["id"]),
            {"code": flight["code"], "on": on.isoformat()},
        )
        return _flight_view(store, get_flight(store, int(flight["id"])))


def _check_incident_link(flight: dict[str, Any], incident: dict[str, Any]) -> None:
    if str(incident["occurred_on"]) != str(flight["flight_date"]):
        raise ConflictError(
            f"incident {incident['code']} occurred"
            f" {incident['occurred_on']}, not on the flight"
            f" date {flight['flight_date']}"
        )
    for key, place in (("station_id", "station"), ("section_id", "section")):
        if (
            incident[key] is not None
            and flight[key] is not None
            and int(incident[key]) != int(flight[key])
        ):
            raise ConflictError(
                f"incident {incident['code']} happened" f" at another {place}"
            )


def complete_flight(
    store: Store,
    actor: str | None,
    flight_ref: str | int,
    *,
    outcome_note: str,
    incident_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    outcome_note = require_text(outcome_note, what="outcome note", max_len=300)
    with store.write():
        flight = get_flight(store, flight_ref)
        check_transition(
            "drone flight", str(flight["status"]), "flown", FLIGHT_STATUSES
        )
        if on < date.fromisoformat(str(flight["flight_date"])):
            raise ValidationError(
                f"{flight['code']} is not due until" f" {flight['flight_date']}"
            )
        incident_id = None
        if incident_ref is not None:
            incident = get_incident(store, incident_ref)
            _check_incident_link(flight, incident)
            incident_id = int(incident["id"])
        store.execute(
            "UPDATE drone_flights SET status = 'flown',"
            " flown_on = ?, outcome_note = ?, incident_id = ?"
            " WHERE id = ?",
            (on.isoformat(), outcome_note, incident_id, flight["id"]),
        )
        store.audit(
            actor,
            "drones.flight.complete",
            "drone_flight",
            int(flight["id"]),
            {"code": flight["code"], "incident": incident_ref},
        )
        return _flight_view(store, get_flight(store, int(flight["id"])))


def link_incident(
    store: Store, actor: str | None, flight_ref: str | int, incident_ref: str | int
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        flight = get_flight(store, flight_ref)
        if flight["status"] != "flown":
            raise ConflictError(
                f"{flight['code']} is {flight['status']};"
                " only a flown flight links an incident"
            )
        if flight["incident_id"] is not None:
            raise ConflictError(f"{flight['code']} already links an incident")
        incident = get_incident(store, incident_ref)
        _check_incident_link(flight, incident)
        store.execute(
            "UPDATE drone_flights SET incident_id = ? WHERE id = ?",
            (incident["id"], flight["id"]),
        )
        store.audit(
            actor,
            "drones.flight.incident",
            "drone_flight",
            int(flight["id"]),
            {"code": flight["code"], "incident": incident["code"]},
        )
        return _flight_view(store, get_flight(store, int(flight["id"])))


def list_pilots(
    store: Store, *, status: str | None = None, on: date | None = None
) -> list[dict[str, Any]]:
    on = on or date.today()
    if status is not None:
        require_choice(status, tuple(PILOT_STATUSES), "status")
    sql = "SELECT * FROM drone_pilots WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    return [
        _pilot_view(store, r, on)
        for r in store.all(sql + " ORDER BY code", tuple(params))
    ]


def show_pilot(
    store: Store, ref: str | int, *, on: date | None = None
) -> dict[str, Any]:
    return _pilot_view(store, get_pilot(store, ref), on or date.today())


def list_flights(
    store: Store,
    *,
    pilot_ref: str | int | None = None,
    status: str | None = None,
    purpose: str | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(FLIGHT_STATUSES), "status")
    if purpose is not None:
        require_choice(purpose, PURPOSES, "purpose")
    sql = "SELECT * FROM drone_flights WHERE 1 = 1"
    params: list[Any] = []
    if pilot_ref is not None:
        sql += " AND pilot_id = ?"
        params.append(get_pilot(store, pilot_ref)["id"])
    for column, value in (("status", status), ("purpose", purpose)):
        if value is not None:
            sql += f" AND {column} = ?"  # noqa: S608
            params.append(value)
    if from_date is not None:
        sql += " AND flight_date >= ?"
        params.append(from_date.isoformat())
    if to_date is not None:
        sql += " AND flight_date <= ?"
        params.append(to_date.isoformat())
    rows = store.all(sql + " ORDER BY flight_date, start_min, code", tuple(params))
    return [_flight_view(store, r) for r in rows]


def show_flight(store: Store, ref: str | int) -> dict[str, Any]:
    return _flight_view(store, get_flight(store, ref))


def due_list(
    store: Store, *, on: date | None = None, within_days: int = 60
) -> dict[str, Any]:
    on = on or date.today()
    require_int_range(within_days, what="within days", low=0, high=3650)
    horizon = (on + timedelta(days=within_days)).isoformat()
    pilots = [p for p in list_pilots(store, on=on) if p["status"] == "active"]
    flights = list_flights(store)
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "insurance_expiring": [
            {"pilot": p["code"], "expires_on": p["insurance_expires_on"]}
            for p in pilots
            if p["commercial"]
            and p["insurance_expires_on"] is not None
            and str(p["insurance_expires_on"]) <= horizon
        ],
        "competency_expiring": [
            {"pilot": p["code"], "expires_on": p["competency_expires_on"]}
            for p in pilots
            if p["competency_expires_on"] is not None
            and str(p["competency_expires_on"]) <= horizon
        ],
        "upcoming_flights": [
            {
                "code": f["code"],
                "pilot": f["pilot"],
                "purpose": f["purpose"],
                "flight_date": f["flight_date"],
                "start": f["start"],
            }
            for f in flights
            if f["status"] == "approved"
            and on.isoformat() <= str(f["flight_date"]) <= horizon
        ],
        "stale_requested": [
            f["code"]
            for f in flights
            if f["status"] == "requested" and str(f["flight_date"]) < on.isoformat()
        ],
        "approved_not_flown": [
            f["code"]
            for f in flights
            if f["status"] == "approved" and str(f["flight_date"]) < on.isoformat()
        ],
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    on = on or date.today()
    pilots, flights = list_pilots(store, on=on), list_flights(store)
    by_status: dict[str, int] = {}
    by_purpose: dict[str, int] = {}
    for f in flights:
        by_status[str(f["status"])] = by_status.get(str(f["status"]), 0) + 1
        by_purpose[str(f["purpose"])] = by_purpose.get(str(f["purpose"]), 0) + 1
    due = due_list(store, on=on)
    return {
        "on": on.isoformat(),
        "pilots": len(pilots),
        "commercial_pilots": sum(1 for p in pilots if p["commercial"]),
        "flights": len(flights),
        "by_status": by_status,
        "by_purpose": by_purpose,
        "flown_minutes": sum(
            int(f["minutes"]) for f in flights if f["status"] == "flown"
        ),
        "fees_flown_cents": sum(
            int(f["fee_cents"]) for f in flights if f["status"] == "flown"
        ),
        "fees_approved_cents": sum(
            int(f["fee_cents"]) for f in flights if f["status"] == "approved"
        ),
        "incidents_linked": sum(1 for f in flights if f["incident"]),
        "insurance_expiring": due["insurance_expiring"],
        "upcoming_flights": due["upcoming_flights"],
    }
