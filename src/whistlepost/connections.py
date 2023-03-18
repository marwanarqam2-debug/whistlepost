"""Protected connections: holding the branch train for the late one.

A heritage line often meets itself at a junction station: passengers
arrive on one service and change onto another.  A connection
protection records that promise for one pair of services on one day
-- the inbound arrives where the outbound departs, the timetable
leaves at least the minimum change time, and the outbound may be
held up to a stated maximum rather than strand people on the
platform.

On the day, ``check`` derives the verdict from evidence, never from
optimism: the inbound's recorded actual running if there is one,
otherwise any disruption decision against it (a stated delay, a
cancellation, a short turn away from the junction), otherwise the
timetable.  The verdict is ``safe`` when the expected arrival plus
the change time still beats the outbound departure, ``tight`` when
holding the outbound within its maximum saves it, and ``broken``
when it cannot be saved.  Holding is a recorded decision with the
minutes actually held; releasing and missing close the protection.
The passenger count at stake comes from live bookings on the
inbound, and confirmed assistance requests are named, because a
held train and a ramp crew are planned together or not at all.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .store import Store, lookup_code_or_id, now_iso
from .trains import get_service
from .values import format_time, require_int_range

STATUSES: dict[str, tuple[str, ...]] = {
    "protected": ("held", "released", "missed"),
    "held": ("released", "missed"),
    "released": (),
    "missed": (),
}
PASSENGER_KINDS = ("timetabled", "special")


def get_protection(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "connection_protections",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such connection protection: {ref!r}")
    return row


def _expected_arrival(
    store: Store, inbound: dict[str, Any], station_id: int
) -> tuple[int | None, str, list[str]]:
    """Expected arrival minute at the junction, and why we think so."""
    reasons: list[str] = []
    actual = store.one(
        "SELECT * FROM service_actuals WHERE service_id = ?",
        (inbound["id"],),
    )
    if actual is not None:
        if actual["outcome"] == "cancelled":
            return None, "actual", [f"inbound {inbound['code']} was cancelled"]
        if actual["actual_arrive_min"] is not None:
            late = int(actual["actual_arrive_min"]) - int(inbound["arrive_min"])
            if late > 0:
                reasons.append(f"inbound arrived {late}min late")
            return int(actual["actual_arrive_min"]), "actual", reasons
        # Part-cancelled or still running: fall through to the plan
        # plus any disruption delay stated for it.
        reasons.append("inbound is running but has not arrived")
    assessments = store.all(
        "SELECT ds.impact, ds.delay_minutes, ds.turn_station_id, d.code"
        " FROM disruption_services ds"
        " JOIN disruptions d ON d.id = ds.disruption_id"
        " WHERE ds.service_id = ? AND d.status IN ('declared', 'recovering')",
        (inbound["id"],),
    )
    delay = 0
    for assessment in assessments:
        if assessment["impact"] == "cancelled":
            return (
                None,
                "disruption",
                [
                    f"inbound {inbound['code']} cancelled under"
                    f" disruption {assessment['code']}"
                ],
            )
        if assessment["impact"] == "short_turned":
            turn_id = assessment["turn_station_id"]
            if turn_id is None or int(turn_id) != station_id:
                turn = (
                    get_station(store, int(turn_id))["code"]
                    if turn_id is not None
                    else "elsewhere"
                )
                return (
                    None,
                    "disruption",
                    [
                        f"inbound {inbound['code']} short-turns at {turn},"
                        " never reaching the junction"
                    ],
                )
            reasons.append("inbound short-turns at the junction itself")
        if assessment["impact"] == "delayed":
            delay = max(delay, int(assessment["delay_minutes"]))
            reasons.append(
                f"disruption {assessment['code']} states"
                f" {assessment['delay_minutes']}min delay"
            )
    if inbound["status"] == "cancelled":
        return None, "timetable", [f"inbound {inbound['code']} is cancelled"]
    basis = "disruption" if delay else "timetable"
    return int(inbound["arrive_min"]) + delay, basis, reasons


def _passengers(store: Store, inbound_id: int) -> tuple[int, int, list[str]]:
    bookings = store.all(
        "SELECT * FROM bookings WHERE service_id = ?"
        " AND status IN ('reserved', 'paid', 'checked_in')",
        (inbound_id,),
    )
    passengers = sum(int(b["party_size"]) for b in bookings)
    assistance = store.all(
        "SELECT a.passenger_name, a.need FROM assistance_requests a"
        " JOIN bookings b ON b.id = a.booking_id"
        " WHERE b.service_id = ?"
        " AND a.status IN ('requested', 'confirmed')",
        (inbound_id,),
    )
    names = [f"{a['passenger_name']} ({a['need']})" for a in assistance]
    return passengers, len(bookings), names


def check(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    """Derive the connection verdict from the day's evidence."""
    inbound = get_service(store, int(row["inbound_service_id"]))
    outbound = get_service(store, int(row["outbound_service_id"]))
    station = get_station(store, int(row["station_id"]))
    expected, basis, reasons = _expected_arrival(store, inbound, int(row["station_id"]))
    passengers, booking_count, assistance = _passengers(store, int(inbound["id"]))
    slack = int(outbound["depart_min"]) - int(inbound["arrive_min"])
    if expected is None:
        verdict = "broken"
        needed_hold = None
    else:
        ready_min = expected + int(row["min_change_minutes"])
        needed_hold = max(0, ready_min - int(outbound["depart_min"]))
        if needed_hold == 0:
            verdict = "safe"
        elif needed_hold <= int(row["hold_max_minutes"]):
            verdict = "tight"
        else:
            verdict = "broken"
            reasons.append(
                f"saving it needs a {needed_hold}min hold, beyond the"
                f" {row['hold_max_minutes']}min maximum"
            )
    if outbound["status"] == "cancelled":
        verdict = "broken"
        reasons.append(f"outbound {outbound['code']} is cancelled")
    return {
        "id": row["id"],
        "code": row["code"],
        "station": station["code"],
        "service_date": inbound["service_date"],
        "inbound": inbound["code"],
        "outbound": outbound["code"],
        "inbound_arrives": format_time(int(inbound["arrive_min"])),
        "expected_arrival": (format_time(expected) if expected is not None else None),
        "outbound_departs": format_time(int(outbound["depart_min"])),
        "effective_departure": format_time(
            int(outbound["depart_min"]) + int(row["held_minutes"])
        ),
        "timetabled_slack_minutes": slack,
        "min_change_minutes": row["min_change_minutes"],
        "hold_max_minutes": row["hold_max_minutes"],
        "held_minutes": row["held_minutes"],
        "status": row["status"],
        "verdict": verdict,
        "basis": basis,
        "needed_hold_minutes": needed_hold,
        "passengers_at_stake": passengers,
        "bookings_at_stake": booking_count,
        "assistance_passengers": assistance,
        "reasons": reasons,
        "decision_note": row["decision_note"],
    }


def protect(
    store: Store,
    actor: str | None,
    *,
    inbound_ref: str | int,
    outbound_ref: str | int,
    on: date,
    min_change_minutes: int = 5,
    hold_max_minutes: int = 10,
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(min_change_minutes, what="minimum change minutes", low=1, high=60)
    require_int_range(hold_max_minutes, what="maximum hold minutes", low=0, high=30)
    with store.write():
        inbound = get_service(store, inbound_ref, on=on)
        outbound = get_service(store, outbound_ref, on=on)
        if inbound["id"] == outbound["id"]:
            raise ValidationError("a connection joins two different services")
        for service, role in ((inbound, "inbound"), (outbound, "outbound")):
            if service["status"] not in ("planned", "confirmed"):
                raise ConflictError(
                    f"{role} service {service['code']} is"
                    f" {service['status']}; only a live service can be"
                    " protected"
                )
            if service["kind"] not in PASSENGER_KINDS:
                raise ConflictError(
                    f"{role} service {service['code']} is a"
                    f" {service['kind']} working; connections protect"
                    " passenger services"
                )
        if inbound["to_station_id"] != outbound["from_station_id"]:
            start = get_station(store, int(inbound["to_station_id"]))
            end = get_station(store, int(outbound["from_station_id"]))
            raise ConflictError(
                f"inbound {inbound['code']} arrives at {start['code']}"
                f" but outbound {outbound['code']} leaves from"
                f" {end['code']}; a connection changes at one station"
            )
        slack = int(outbound["depart_min"]) - int(inbound["arrive_min"])
        if slack < min_change_minutes:
            raise ConflictError(
                f"the timetable leaves {slack}min to change, under the"
                f" {min_change_minutes}min minimum; this is not a"
                " connection worth protecting"
            )
        clash = store.one(
            "SELECT code FROM connection_protections"
            " WHERE inbound_service_id = ? AND outbound_service_id = ?"
            " AND status IN ('protected', 'held')",
            (inbound["id"], outbound["id"]),
        )
        if clash is not None:
            raise ConflictError(
                f"{clash['code']} already protects"
                f" {inbound['code']} into {outbound['code']}"
            )
        code = next_code(store, "connection_protections", "CON")
        protection_id = store.execute(
            "INSERT INTO connection_protections (code,"
            " inbound_service_id, outbound_service_id, station_id,"
            " min_change_minutes, hold_max_minutes, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'protected', ?)",
            (
                code,
                inbound["id"],
                outbound["id"],
                inbound["to_station_id"],
                min_change_minutes,
                hold_max_minutes,
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "connection.protect",
            "connection_protection",
            protection_id,
            {
                "code": code,
                "inbound": inbound["code"],
                "outbound": outbound["code"],
                "slack_minutes": slack,
            },
        )
        return check(store, get_protection(store, protection_id))


def hold(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    minutes: int,
    note: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(minutes, what="hold minutes", low=1, high=30)
    with store.write():
        row = get_protection(store, ref)
        check_transition("connection", str(row["status"]), "held", STATUSES)
        if minutes > int(row["hold_max_minutes"]):
            raise ConflictError(
                f"holding {minutes}min exceeds the"
                f" {row['hold_max_minutes']}min maximum agreed for"
                f" {row['code']}"
            )
        verdict = check(store, row)
        needed = verdict["needed_hold_minutes"]
        if needed is None:
            raise ConflictError(
                f"{row['code']} is broken beyond holding:"
                f" {'; '.join(verdict['reasons'])}"
            )
        if minutes < int(needed):
            raise ConflictError(
                f"a {minutes}min hold does not save {row['code']};"
                f" it needs {needed}min"
            )
        store.execute(
            "UPDATE connection_protections SET status = 'held',"
            " held_minutes = ?, decision_note = ? WHERE id = ?",
            (minutes, note.strip()[:300], row["id"]),
        )
        store.audit(
            actor,
            "connection.hold",
            "connection_protection",
            int(row["id"]),
            {"code": row["code"], "minutes": minutes},
        )
        return check(store, get_protection(store, int(row["id"])))


def close(
    store: Store,
    actor: str | None,
    ref: str | int,
    *,
    status: str,
    note: str = "",
) -> dict[str, Any]:
    """Release a made connection, or record it missed."""
    actor = require_actor(actor)
    if status not in ("released", "missed"):
        raise ValidationError("a connection closes as released or missed")
    with store.write():
        row = get_protection(store, ref)
        check_transition("connection", str(row["status"]), status, STATUSES)
        verdict = check(store, row)
        if status == "released" and verdict["verdict"] == "broken":
            raise ConflictError(
                f"{row['code']} is broken, not made:"
                f" {'; '.join(verdict['reasons'])}; record it missed"
            )
        if status == "missed" and verdict["verdict"] == "safe":
            raise ConflictError(
                f"{row['code']} is safe on the evidence; release it"
                " rather than recording a miss that did not happen"
            )
        store.execute(
            "UPDATE connection_protections SET status = ?,"
            " decision_note = ? WHERE id = ?",
            (status, note.strip()[:300], row["id"]),
        )
        store.audit(
            actor,
            "connection.close",
            "connection_protection",
            int(row["id"]),
            {"code": row["code"], "to": status},
        )
        return check(store, get_protection(store, int(row["id"])))


def show(store: Store, ref: str | int) -> dict[str, Any]:
    return check(store, get_protection(store, ref))


def list_protections(
    store: Store,
    *,
    on: date | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"unknown connection status: {status!r}")
    sql = (
        "SELECT cp.* FROM connection_protections cp"
        " JOIN services s ON s.id = cp.inbound_service_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if on is not None:
        sql += " AND s.service_date = ?"
        params.append(on.isoformat())
    if status is not None:
        sql += " AND cp.status = ?"
        params.append(status)
    sql += " ORDER BY s.service_date, s.arrive_min, cp.code"
    return [check(store, r) for r in store.all(sql, tuple(params))]


def connection_report(
    store: Store, *, from_date: date, to_date: date
) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = list_protections(store)
    rows = [
        r
        for r in rows
        if from_date.isoformat() <= str(r["service_date"]) <= to_date.isoformat()
    ]
    by_verdict: dict[str, int] = {}
    for row in rows:
        verdict = str(row["verdict"])
        by_verdict[verdict] = by_verdict.get(verdict, 0) + 1
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "protections": len(rows),
        "held": sum(1 for r in rows if r["status"] == "held"),
        "released": sum(1 for r in rows if r["status"] == "released"),
        "missed": sum(1 for r in rows if r["status"] == "missed"),
        "still_protected": sum(1 for r in rows if r["status"] == "protected"),
        "held_minutes_total": sum(int(r["held_minutes"]) for r in rows),
        "passengers_at_stake": sum(int(r["passengers_at_stake"]) for r in rows),
        "by_verdict": [
            {"verdict": k, "connections": n} for k, n in sorted(by_verdict.items())
        ],
    }
