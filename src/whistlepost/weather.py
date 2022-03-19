"""Weather observations and the speed restrictions they impose.

Heritage lines run exposed to the weather: heat buckles rail and risks
lineside fires behind a steam locomotive, fog hides signals, flood
water undermines ballast, leaf fall destroys adhesion. An observation
records what was measured at a station or on a section; the module
derives the restriction the measurement warrants, and imposing it puts
a dated speed cap (or outright closure) on a section.

Restrictions are windows, not flags. Several may overlap on one
section and the strictest governs, so lifting the strictest falls
back to the next instead of pretending the line is clear. Planning or
confirming a service consults the caps in force over its window: a
closure refuses the service, and a cap that makes the booked time
unachievable refuses it too. Restrictions already in force against
booked trains are reported with the delay each train should expect.
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_section, get_station, sections_between
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .values import format_time, normalize_code, require_int_range, require_text

CONDITIONS = (
    "clear",
    "heat",
    "high_wind",
    "fog",
    "flood",
    "snow",
    "ice",
    "leaf_fall",
    "lightning",
)
CAUSES = tuple(c for c in CONDITIONS if c != "clear")
RESTRICTION_KINDS = ("speed", "closure")
_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "imposed": ("lifted", "expired", "cancelled"),
    "lifted": (),
    "expired": (),
    "cancelled": (),
}
RESTRICTION_STATUSES = tuple(_TRANSITIONS)

# The measurement each condition must carry to mean anything: fog
# without a visibility figure cannot justify a cap, and so on.
_REQUIRED_MEASUREMENT = {
    "heat": "temperature_c_x10",
    "ice": "temperature_c_x10",
    "snow": "temperature_c_x10",
    "high_wind": "wind_kmh",
    "fog": "visibility_m",
    "flood": "rainfall_mm_x10",
}
_MEASUREMENT_RANGES = {
    "temperature_c_x10": (-300, 500),
    "wind_kmh": (0, 250),
    "visibility_m": (0, 100000),
    "rainfall_mm_x10": (0, 10000),
}


def _moment(on: date, minute: int) -> int:
    return on.toordinal() * 1440 + minute


def _row_moment(row: dict[str, Any], prefix: str) -> int:
    return _moment(date.fromisoformat(row[f"{prefix}_on"]), row[f"{prefix}_min"])


def recommendation(
    condition: str,
    *,
    temperature_c_x10: int | None = None,
    wind_kmh: int | None = None,
    visibility_m: int | None = None,
    rainfall_mm_x10: int | None = None,
) -> dict[str, Any]:
    """The restriction a measurement warrants (action none/speed/closure)."""
    if condition not in CONDITIONS:
        raise ValidationError(f"condition must be one of {CONDITIONS}: {condition!r}")

    def speed(cap: int, why: str) -> dict[str, Any]:
        return {"action": "speed", "max_speed_kmh": cap, "reason": why}

    def closure(why: str) -> dict[str, Any]:
        return {"action": "closure", "max_speed_kmh": None, "reason": why}

    def none(why: str) -> dict[str, Any]:
        return {"action": "none", "max_speed_kmh": None, "reason": why}

    if condition == "clear":
        return none("conditions reported clear")
    if condition == "fog":
        if visibility_m is None:
            raise ValidationError("a fog observation needs a visibility figure")
        if visibility_m < 50:
            return closure(f"visibility {visibility_m}m: signals cannot be sighted")
        if visibility_m < 200:
            return speed(15, f"visibility {visibility_m}m: caution working")
        if visibility_m < 500:
            return speed(25, f"visibility {visibility_m}m: reduced sighting")
        return none(f"visibility {visibility_m}m is workable")
    if condition == "high_wind":
        if wind_kmh is None:
            raise ValidationError("a high_wind observation needs a wind speed")
        if wind_kmh >= 100:
            return closure(f"wind {wind_kmh}km/h: trees and debris on the line")
        if wind_kmh >= 75:
            return speed(20, f"wind {wind_kmh}km/h: gusting across the line")
        if wind_kmh >= 55:
            return speed(30, f"wind {wind_kmh}km/h: strong crosswind")
        return none(f"wind {wind_kmh}km/h is workable")
    if condition == "heat":
        if temperature_c_x10 is None:
            raise ValidationError("a heat observation needs a temperature")
        if temperature_c_x10 >= 380:
            return speed(20, "extreme heat: rail buckling and lineside fire risk")
        if temperature_c_x10 >= 340:
            return speed(30, "hot rail: buckling watch")
        return none("temperature is workable")
    if condition == "ice":
        if temperature_c_x10 is None:
            raise ValidationError("an ice observation needs a temperature")
        if temperature_c_x10 <= -50:
            return speed(20, "hard frost: points and brakes at risk")
        if temperature_c_x10 <= 0:
            return speed(30, "freezing: railhead ice")
        return none("above freezing")
    if condition == "snow":
        if temperature_c_x10 is None:
            raise ValidationError("a snow observation needs a temperature")
        if temperature_c_x10 <= -50:
            return closure("heavy snow in hard frost: line impassable")
        return speed(20, "snow on the line: adhesion and points at risk")
    if condition == "flood":
        if rainfall_mm_x10 is None:
            raise ValidationError("a flood observation needs a rainfall figure")
        if rainfall_mm_x10 >= 300:
            return closure("flood water over the ballast")
        return speed(15, "standing water: ballast may be undermined")
    if condition == "leaf_fall":
        return speed(25, "leaf fall: adhesion is poor, braking distances grow")
    return closure("lightning over the line: staff and signalling at risk")


def get_observation(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "weather_observations", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such weather observation: {ref!r}")
    return row


def get_restriction(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "weather_restrictions", "code", ref, normalize=normalize_code
    )
    if row is None:
        raise NotFoundError(f"no such weather restriction: {ref!r}")
    return row


def _observation_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    where = (
        get_station(store, row["station_id"])["code"]
        if row["station_id"] is not None
        else get_section(store, row["section_id"])["code"]
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "where": where,
        "at_station": row["station_id"] is not None,
        "condition": row["condition"],
        "observed_on": row["observed_on"],
        "observed_at": format_time(row["observed_min"]),
        "temperature_c": (
            row["temperature_c_x10"] / 10
            if row["temperature_c_x10"] is not None
            else None
        ),
        "wind_kmh": row["wind_kmh"],
        "visibility_m": row["visibility_m"],
        "rainfall_mm": (
            row["rainfall_mm_x10"] / 10 if row["rainfall_mm_x10"] is not None else None
        ),
        "notes": row["notes"],
        "recommendation": recommendation(
            row["condition"],
            temperature_c_x10=row["temperature_c_x10"],
            wind_kmh=row["wind_kmh"],
            visibility_m=row["visibility_m"],
            rainfall_mm_x10=row["rainfall_mm_x10"],
        ),
    }


def record_observation(
    store: Store,
    actor: str | None,
    *,
    condition: str,
    observed_on: date,
    observed_min: int,
    station: str | int | None = None,
    section: str | int | None = None,
    temperature_c_x10: int | None = None,
    wind_kmh: int | None = None,
    visibility_m: int | None = None,
    rainfall_mm_x10: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if condition not in CONDITIONS:
        raise ValidationError(f"condition must be one of {CONDITIONS}: {condition!r}")
    require_int_range(observed_min, what="observed minute", low=0, high=1439)
    if (station is None) == (section is None):
        raise ValidationError("an observation is at a station or on a section")
    measurements = {
        "temperature_c_x10": temperature_c_x10,
        "wind_kmh": wind_kmh,
        "visibility_m": visibility_m,
        "rainfall_mm_x10": rainfall_mm_x10,
    }
    for name, value in measurements.items():
        if value is not None:
            low, high = _MEASUREMENT_RANGES[name]
            require_int_range(value, what=name, low=low, high=high)
    required = _REQUIRED_MEASUREMENT.get(condition)
    if required is not None and measurements[required] is None:
        raise ValidationError(f"a {condition} observation needs {required}")
    notes = notes.strip()
    if len(notes) > 300:
        raise ValidationError("notes are longer than 300 characters")
    with store.write():
        station_id = get_station(store, station)["id"] if station is not None else None
        section_id = get_section(store, section)["id"] if section is not None else None
        code = next_code(store, "weather_observations", "WX")
        obs_id = store.execute(
            "INSERT INTO weather_observations (code, station_id, section_id,"
            " condition, observed_on, observed_min, temperature_c_x10,"
            " wind_kmh, visibility_m, rainfall_mm_x10, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                station_id,
                section_id,
                condition,
                observed_on.isoformat(),
                observed_min,
                temperature_c_x10,
                wind_kmh,
                visibility_m,
                rainfall_mm_x10,
                notes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "weather.observe",
            "weather_observation",
            obs_id,
            {"code": code, "condition": condition},
        )
        return _observation_view(store, get_observation(store, obs_id))


def list_observations(
    store: Store,
    *,
    condition: str | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if condition is not None and condition not in CONDITIONS:
        raise ValidationError(f"unknown condition: {condition!r}")
    sql = "SELECT * FROM weather_observations WHERE 1 = 1"
    params: list[Any] = []
    if condition is not None:
        sql += " AND condition = ?"
        params.append(condition)
    if on is not None:
        sql += " AND observed_on = ?"
        params.append(on.isoformat())
    sql += " ORDER BY observed_on, observed_min, id"
    return [_observation_view(store, r) for r in store.all(sql, tuple(params))]


def _restriction_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "section": get_section(store, row["section_id"])["code"],
        "cause": row["cause"],
        "kind": row["kind"],
        "max_speed_kmh": row["max_speed_kmh"],
        "starts_on": row["starts_on"],
        "starts_at": format_time(row["starts_min"]),
        "ends_on": row["ends_on"],
        "ends_at": format_time(row["ends_min"]),
        "status": row["status"],
        "reason": row["reason"],
    }
    if row["observation_id"] is not None:
        view["observation"] = get_observation(store, row["observation_id"])["code"]
    if row["status"] != "imposed":
        view["closed_on"] = row["closed_on"]
        view["closure_reason"] = row["closure_reason"]
    return view


def _effective_kmh(row: dict[str, Any]) -> int:
    """A restriction's cap as a number; a closure caps at zero."""
    return 0 if row["kind"] == "closure" else int(row["max_speed_kmh"])


def overlapping_restrictions(
    store: Store,
    section_id: int,
    *,
    start_moment: int,
    end_moment: int,
) -> list[dict[str, Any]]:
    """Imposed restrictions on a section overlapping a window."""
    rows = store.all(
        "SELECT * FROM weather_restrictions"
        " WHERE section_id = ? AND status = 'imposed'",
        (section_id,),
    )
    return [
        r
        for r in rows
        if _row_moment(r, "starts") < end_moment
        and start_moment < _row_moment(r, "ends")
    ]


def speed_cap(
    store: Store,
    section_id: int,
    *,
    on: date,
    depart_min: int,
    arrive_min: int,
) -> int | None:
    """Strictest weather cap over a window: 0 = closed, None = no cap."""
    rows = overlapping_restrictions(
        store,
        section_id,
        start_moment=_moment(on, depart_min),
        end_moment=_moment(on, arrive_min),
    )
    if not rows:
        return None
    return min(_effective_kmh(r) for r in rows)


def route_caps(
    store: Store,
    sections: list[dict[str, Any]],
    *,
    on: date,
    depart_min: int,
    arrive_min: int,
) -> dict[int, int]:
    """Weather caps by section id for a service window (0 = closure)."""
    caps: dict[int, int] = {}
    for section in sections:
        cap = speed_cap(
            store, section["id"], on=on, depart_min=depart_min, arrive_min=arrive_min
        )
        if cap is not None:
            caps[int(section["id"])] = cap
    return caps


def impose_restriction(
    store: Store,
    actor: str | None,
    *,
    starts_on: date,
    starts_min: int,
    ends_on: date,
    ends_min: int,
    section: str | int | None = None,
    observation: str | int | None = None,
    cause: str | None = None,
    kind: str | None = None,
    max_speed_kmh: int | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Impose a cap or closure on a section for a window.

    With an observation named, the section, cause and cap default from
    what was measured; explicit values override the recommendation.
    An overlapping restriction that is already at least as strict makes
    the new one redundant and is refused; a stricter one is allowed
    and governs until it is lifted.
    """
    actor = require_actor(actor)
    require_int_range(starts_min, what="start minute", low=0, high=1439)
    require_int_range(ends_min, what="end minute", low=1, high=1440)
    if _moment(ends_on, ends_min) <= _moment(starts_on, starts_min):
        raise ValidationError("a restriction must end after it starts")
    if kind is not None and kind not in RESTRICTION_KINDS:
        raise ValidationError(f"kind must be one of {RESTRICTION_KINDS}: {kind!r}")
    if max_speed_kmh is not None:
        require_int_range(max_speed_kmh, what="max speed km/h", low=5, high=160)
    reason = reason.strip()
    if len(reason) > 300:
        raise ValidationError("reason is longer than 300 characters")
    with store.write():
        obs = get_observation(store, observation) if observation is not None else None
        if obs is not None:
            if obs["condition"] == "clear":
                raise ValidationError(
                    f"observation {obs['code']} reports clear conditions;"
                    " it cannot justify a restriction"
                )
            if cause is None:
                cause = obs["condition"]
            elif cause != obs["condition"]:
                raise ValidationError(
                    f"cause {cause!r} does not match observation"
                    f" {obs['code']} ({obs['condition']})"
                )
            if section is None:
                if obs["section_id"] is None:
                    raise ValidationError(
                        f"observation {obs['code']} was at a station;"
                        " name the section to restrict"
                    )
                section_row = get_section(store, obs["section_id"])
            else:
                section_row = get_section(store, section)
                if (
                    obs["section_id"] is not None
                    and section_row["id"] != (obs["section_id"])
                ):
                    raise ValidationError(
                        f"observation {obs['code']} was on another section"
                    )
            if kind is None and max_speed_kmh is None:
                advice = recommendation(
                    obs["condition"],
                    temperature_c_x10=obs["temperature_c_x10"],
                    wind_kmh=obs["wind_kmh"],
                    visibility_m=obs["visibility_m"],
                    rainfall_mm_x10=obs["rainfall_mm_x10"],
                )
                if advice["action"] == "none":
                    raise ValidationError(
                        f"observation {obs['code']} warrants no restriction"
                        f" ({advice['reason']}); give an explicit cap or closure"
                    )
                kind = str(advice["action"])
                max_speed_kmh = advice["max_speed_kmh"]
                reason = reason or str(advice["reason"])
        else:
            if section is None:
                raise ValidationError("name a section (or an observation on one)")
            section_row = get_section(store, section)
        if cause is None or cause not in CAUSES:
            raise ValidationError(f"cause must be one of {CAUSES}: {cause!r}")
        if kind is None:
            kind = "speed" if max_speed_kmh is not None else None
        if kind is None:
            raise ValidationError("give --max-speed for a cap or --closure")
        if kind == "closure":
            if max_speed_kmh is not None:
                raise ValidationError("a closure carries no speed cap")
        elif max_speed_kmh is None:
            raise ValidationError("a speed restriction needs a max speed")
        elif max_speed_kmh >= section_row["speed_limit_kmh"]:
            raise ValidationError(
                f"cap {max_speed_kmh}km/h is not below section"
                f" {section_row['code']}'s {section_row['speed_limit_kmh']}km/h"
                " limit; it would restrict nothing"
            )
        if section_row["status"] == "closed":
            raise ConflictError(
                f"section {section_row['code']} is already closed;"
                " a weather restriction adds nothing"
            )
        reason = require_text(reason, what="restriction reason", max_len=300)
        new_cap = 0 if kind == "closure" else int(max_speed_kmh or 0)
        for other in overlapping_restrictions(
            store,
            section_row["id"],
            start_moment=_moment(starts_on, starts_min),
            end_moment=_moment(ends_on, ends_min),
        ):
            if _effective_kmh(other) <= new_cap:
                existing = (
                    "closed"
                    if other["kind"] == "closure"
                    else f"{other['max_speed_kmh']}km/h"
                )
                raise ConflictError(
                    f"section {section_row['code']} is already restricted by"
                    f" {other['code']} ({other['cause']}, {existing})"
                    " over that window"
                )
        code = next_code(store, "weather_restrictions", "WR")
        restriction_id = store.execute(
            "INSERT INTO weather_restrictions (code, section_id,"
            " observation_id, cause, kind, max_speed_kmh, starts_on,"
            " starts_min, ends_on, ends_min, reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                section_row["id"],
                obs["id"] if obs else None,
                cause,
                kind,
                max_speed_kmh,
                starts_on.isoformat(),
                starts_min,
                ends_on.isoformat(),
                ends_min,
                reason,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "weather.restriction_impose",
            "weather_restriction",
            restriction_id,
            {"code": code, "section": section_row["code"], "cause": cause},
        )
        return _restriction_view(store, get_restriction(store, restriction_id))


def _close_restriction(
    store: Store,
    actor: str,
    row: dict[str, Any],
    *,
    status: str,
    on: date,
    minute: int,
    reason: str,
) -> dict[str, Any]:
    check_transition("weather restriction", row["status"], status, _TRANSITIONS)
    store.execute(
        "UPDATE weather_restrictions SET status = ?, closed_on = ?,"
        " closed_min = ?, closure_reason = ? WHERE id = ?",
        (status, on.isoformat(), minute, reason, row["id"]),
    )
    store.audit(
        actor,
        f"weather.restriction_{status}",
        "weather_restriction",
        row["id"],
        {"code": row["code"], "reason": reason},
    )
    return _restriction_view(store, get_restriction(store, row["id"]))


def lift_restriction(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date,
    minute: int,
    reason: str,
) -> dict[str, Any]:
    """Lift a restriction in force; a future one is cancelled instead."""
    actor = require_actor(actor)
    require_int_range(minute, what="lift minute", low=0, high=1440)
    reason = require_text(reason, what="lift reason", max_len=300)
    with store.write():
        row = get_restriction(store, ref)
        moment = _moment(on, minute)
        if moment < _row_moment(row, "starts"):
            raise ConflictError(
                f"restriction {row['code']} has not started yet; cancel it instead"
            )
        if moment >= _row_moment(row, "ends"):
            raise ConflictError(
                f"restriction {row['code']} has already ended; sweep it to expired"
            )
        return _close_restriction(
            store, actor, row, status="lifted", on=on, minute=minute, reason=reason
        )


def cancel_restriction(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    on: date,
    minute: int,
    reason: str,
) -> dict[str, Any]:
    """Cancel a restriction that has not started yet."""
    actor = require_actor(actor)
    require_int_range(minute, what="cancel minute", low=0, high=1440)
    reason = require_text(reason, what="cancel reason", max_len=300)
    with store.write():
        row = get_restriction(store, ref)
        if _moment(on, minute) >= _row_moment(row, "starts"):
            raise ConflictError(
                f"restriction {row['code']} is already in force; lift it instead"
            )
        return _close_restriction(
            store, actor, row, status="cancelled", on=on, minute=minute, reason=reason
        )


def expire_restrictions(
    store: Store, actor: str | None, *, on: date, minute: int
) -> list[dict[str, Any]]:
    """Sweep imposed restrictions whose window has ended to expired."""
    actor = require_actor(actor)
    require_int_range(minute, what="sweep minute", low=0, high=1440)
    moment = _moment(on, minute)
    with store.write():
        rows = store.all(
            "SELECT * FROM weather_restrictions WHERE status = 'imposed'"
            " ORDER BY ends_on, ends_min, id"
        )
        expired = [
            _close_restriction(
                store,
                actor,
                row,
                status="expired",
                on=date.fromisoformat(row["ends_on"]),
                minute=row["ends_min"],
                reason="window ended",
            )
            for row in rows
            if _row_moment(row, "ends") <= moment
        ]
        return expired


def list_restrictions(
    store: Store,
    *,
    status: str | None = None,
    section: str | int | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in RESTRICTION_STATUSES:
        raise ValidationError(f"unknown restriction status: {status!r}")
    sql = "SELECT * FROM weather_restrictions WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if section is not None:
        sql += " AND section_id = ?"
        params.append(get_section(store, section)["id"])
    if on is not None:
        sql += " AND starts_on <= ? AND ends_on >= ?"
        params.extend([on.isoformat(), on.isoformat()])
    sql += " ORDER BY starts_on, starts_min, id"
    return [_restriction_view(store, r) for r in store.all(sql, tuple(params))]


def show_restriction(store: Store, ref: str | int) -> dict[str, Any]:
    view = _restriction_view(store, get_restriction(store, ref))
    view["affected_services"] = affected_services(store, ref)
    return view


def _service_delay(
    store: Store, service: dict[str, Any], section: dict[str, Any], cap: int
) -> int | None:
    """Extra minutes over one section at the cap; None if closed."""
    if cap == 0:
        return None
    loco = store.one(
        "SELECT l.max_speed_kmh AS kmh FROM formations f"
        " JOIN locomotives l ON l.id = f.locomotive_id WHERE f.id = ?",
        (service["formation_id"],),
    )
    normal = min(section["speed_limit_kmh"], int(loco["kmh"]) if loco else 160)
    if section["status"] == "restricted":
        normal = min(normal, 15)
    if cap >= normal:
        return 0
    length_km = section["length_m"] / 1000
    return int(math.ceil(length_km / cap * 60 - length_km / normal * 60))


def affected_services(store: Store, ref: str | int) -> list[dict[str, Any]]:
    """Booked trains a restriction bites, with the delay to expect."""
    row = get_restriction(store, ref)
    section = get_section(store, row["section_id"])
    cap = _effective_kmh(row)
    start, end = _row_moment(row, "starts"), _row_moment(row, "ends")
    affected: list[dict[str, Any]] = []
    services = store.all(
        "SELECT * FROM services WHERE status IN ('planned', 'confirmed')"
        " AND service_date BETWEEN ? AND ?"
        " ORDER BY service_date, depart_min, code",
        (row["starts_on"], row["ends_on"]),
    )
    for service in services:
        day = date.fromisoformat(service["service_date"])
        if not (
            _moment(day, service["depart_min"]) < end
            and start < _moment(day, service["arrive_min"])
        ):
            continue
        route = sections_between(
            store, service["from_station_id"], service["to_station_id"]
        )
        if section["id"] not in {s["id"] for s in route}:
            continue
        delay = _service_delay(store, service, section, cap)
        if delay == 0:
            continue
        affected.append(
            {
                "service": service["code"],
                "service_date": service["service_date"],
                "depart": format_time(service["depart_min"]),
                "arrive": format_time(service["arrive_min"]),
                "status": service["status"],
                "section": section["code"],
                "cannot_run": delay is None,
                "expected_delay_min": delay,
            }
        )
    return affected


def service_warnings(
    store: Store, service_ref: str | int, *, on: date | None = None
) -> list[dict[str, Any]]:
    """Weather restrictions biting one booked service, worst first."""
    service = None
    if isinstance(service_ref, int) or str(service_ref).isdigit():
        service = store.one("SELECT * FROM services WHERE id = ?", (int(service_ref),))
    if service is None:
        code = normalize_code(str(service_ref), what="service code")
        if on is not None:
            service = store.one(
                "SELECT * FROM services WHERE code = ? AND service_date = ?",
                (code, on.isoformat()),
            )
        else:
            rows = store.all(
                "SELECT * FROM services WHERE code = ? ORDER BY service_date",
                (code,),
            )
            if len(rows) > 1:
                raise ValidationError(
                    f"service {code} runs on several dates; give --on to pick one"
                )
            service = rows[0] if rows else None
    if service is None:
        raise NotFoundError(f"no such service: {service_ref!r}")
    day = date.fromisoformat(service["service_date"])
    warnings: list[dict[str, Any]] = []
    for section in sections_between(
        store, service["from_station_id"], service["to_station_id"]
    ):
        for row in overlapping_restrictions(
            store,
            section["id"],
            start_moment=_moment(day, service["depart_min"]),
            end_moment=_moment(day, service["arrive_min"]),
        ):
            delay = _service_delay(store, service, section, _effective_kmh(row))
            if delay == 0:
                continue
            warnings.append(
                {
                    "restriction": row["code"],
                    "section": section["code"],
                    "cause": row["cause"],
                    "kind": row["kind"],
                    "max_speed_kmh": row["max_speed_kmh"],
                    "cannot_run": delay is None,
                    "expected_delay_min": delay,
                }
            )
    warnings.sort(key=lambda w: (not w["cannot_run"], -(w["expected_delay_min"] or 0)))
    return warnings


def weather_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    observations = store.all(
        "SELECT condition, COUNT(*) AS n FROM weather_observations"
        " WHERE observed_on BETWEEN ? AND ? GROUP BY condition",
        (from_date.isoformat(), to_date.isoformat()),
    )
    restrictions = store.all(
        "SELECT * FROM weather_restrictions"
        " WHERE starts_on <= ? AND ends_on >= ? ORDER BY starts_on, id",
        (to_date.isoformat(), from_date.isoformat()),
    )
    by_cause: dict[str, int] = {}
    by_status: dict[str, int] = {}
    restricted_minutes = 0
    affected: set[tuple[str, str]] = set()
    for row in restrictions:
        by_cause[row["cause"]] = by_cause.get(row["cause"], 0) + 1
        by_status[row["status"]] = by_status.get(row["status"], 0) + 1
        if row["status"] != "cancelled":
            start = max(_row_moment(row, "starts"), _moment(from_date, 0))
            finish = _row_moment(row, "ends")
            if row["status"] in ("lifted", "expired") and row["closed_on"]:
                finish = min(
                    finish,
                    _moment(date.fromisoformat(row["closed_on"]), row["closed_min"]),
                )
            finish = min(finish, _moment(to_date, 1440))
            restricted_minutes += max(0, finish - start)
        for hit in affected_services(store, row["id"]):
            affected.add((hit["service"], hit["service_date"]))
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "observations_by_condition": [
            {"condition": r["condition"], "count": int(r["n"])}
            for r in sorted(observations, key=lambda r: r["condition"])
        ],
        "restrictions": len(restrictions),
        "closures": sum(1 for r in restrictions if r["kind"] == "closure"),
        "restrictions_by_cause": [
            {"cause": cause, "count": n} for cause, n in sorted(by_cause.items())
        ],
        "restrictions_by_status": by_status,
        "restricted_section_hours": round(restricted_minutes / 60, 1),
        "affected_services": len(affected),
    }
