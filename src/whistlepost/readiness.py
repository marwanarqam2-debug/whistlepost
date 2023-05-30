"""Operating-day readiness: one sign-off before the first train.

Every morning somebody has to say the railway may run.  That judgement
is scattered across the book -- services and their formations, crew
rosters and competencies, boiler certificates and fitness-to-run
exams, open defects, possessions, weather restrictions, operating
notices nobody has acknowledged, crossing faults.  An operating day
pulls those threads together for one date: ``assess`` derives a list
of checks from the live records (never from optimism), each check a
blocker, a caution or plain information, and the verdict follows the
worst open check.

Blockers cannot be waved away.  Cautions can be accepted by a named
person with a reason, and that acceptance survives re-assessment --
fixing one problem and re-running the assessment must not resurrect
a caution the duty officer already weighed.  Sign-off needs an
assessed day with no open blockers and no unaccepted cautions; a day
that cannot run is stood down with a reason instead.  Once signed
off, the day is frozen: re-assessing history would rewrite the
evidence the decision was made on.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .errors import ConflictError, NotFoundError, ValidationError
from .mutations import check_transition, require_actor
from .stock import locomotive_fitness, vehicle_fitness
from .store import Store, lookup_code_or_id, now_iso
from .values import require_text

STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("assessed", "stood_down"),
    "assessed": ("signed_off", "stood_down"),
    "signed_off": (),
    "stood_down": (),
}
SEVERITIES = ("blocker", "caution", "info")
CATEGORIES = (
    "services",
    "stock",
    "crew",
    "infrastructure",
    "weather",
    "notices",
    "passengers",
)
# Certificates and exams expiring inside this window are cautions:
# legal today, a problem before the month is out.
EXPIRY_CAUTION_DAYS = 30
REQUIRED_ROLES = ("driver", "guard")
STEAM_ROLES = ("driver", "fireman", "guard")


def get_day(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store,
        "operating_days",
        "code",
        ref,
        normalize=lambda v: v.strip().upper(),
    )
    if row is None:
        raise NotFoundError(f"no such operating day: {ref!r}")
    return row


def _check_view(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "category": row["category"],
        "severity": row["severity"],
        "entity_kind": row["entity_kind"],
        "entity_ref": row["entity_ref"],
        "message": row["message"],
        "status": row["status"],
        "accepted_by": row["accepted_by"],
        "accepted_note": row["accepted_note"],
    }


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    checks = store.all(
        "SELECT * FROM readiness_checks WHERE operating_day_id = ?"
        " ORDER BY CASE severity WHEN 'blocker' THEN 0"
        " WHEN 'caution' THEN 1 ELSE 2 END, category, id",
        (row["id"],),
    )
    counts = {severity: 0 for severity in SEVERITIES}
    open_counts = {severity: 0 for severity in SEVERITIES}
    for check in checks:
        counts[check["severity"]] += 1
        if check["status"] == "open":
            open_counts[check["severity"]] += 1
    services = store.one(
        "SELECT COUNT(*) AS n FROM services WHERE service_date = ?"
        " AND status IN ('planned', 'confirmed')",
        (row["day_date"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "day_date": row["day_date"],
        "duty_officer": row["duty_officer"],
        "status": row["status"],
        "verdict": row["verdict"] or None,
        "services": int(services["n"]) if services else 0,
        "checks": [_check_view(c) for c in checks],
        "counts": counts,
        "open_counts": open_counts,
        "assessed_at": row["assessed_at"],
        "signed_off_by": row["signed_off_by"],
        "signed_off_at": row["signed_off_at"],
        "note": row["note"],
    }


def open_day(
    store: Store, actor: str, *, on: date, duty_officer: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    officer = require_text(duty_officer, what="duty officer", max_len=80)
    with store.write():
        existing = store.one(
            "SELECT code FROM operating_days WHERE day_date = ?",
            (on.isoformat(),),
        )
        if existing is not None:
            raise ConflictError(
                f"{on.isoformat()} already has operating day" f" {existing['code']}"
            )
        code = next_code(store, "operating_days", "DAY")
        day_id = store.execute(
            "INSERT INTO operating_days (code, day_date, duty_officer,"
            " status, created_at) VALUES (?, ?, ?, 'draft', ?)",
            (code, on.isoformat(), officer, now_iso()),
        )
        store.audit(
            actor,
            "operating_day.open",
            "operating_day",
            day_id,
            {"code": code, "day_date": on.isoformat()},
        )
        return _view(store, get_day(store, day_id))


class _Collector:
    """Accumulates derived checks, de-duplicated by fingerprint."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, str, str]] = []
        self._seen: set[tuple[str, str, str]] = set()

    def add(
        self,
        category: str,
        severity: str,
        entity_kind: str,
        entity_ref: str,
        message: str,
    ) -> None:
        key = (category, entity_ref, message)
        if key in self._seen:
            return
        self._seen.add(key)
        self.rows.append((category, severity, entity_kind, entity_ref, message))


def _service_checks(store: Store, on: date, out: _Collector) -> list[dict[str, Any]]:
    services = store.all(
        "SELECT s.*, f.code AS formation_code, f.status AS formation_status,"
        " f.locomotive_id FROM services s"
        " JOIN formations f ON f.id = s.formation_id"
        " WHERE s.service_date = ? AND s.status IN ('planned', 'confirmed')"
        " ORDER BY s.depart_min, s.code",
        (on.isoformat(),),
    )
    if not services:
        out.add(
            "services",
            "blocker",
            "day",
            on.isoformat(),
            "no live services are booked for this day",
        )
        return services
    for service in services:
        if service["status"] == "planned":
            out.add(
                "services",
                "caution",
                "service",
                service["code"],
                f"service {service['code']} is still planned," " not confirmed",
            )
        if service["formation_status"] != "ready":
            out.add(
                "services",
                "blocker",
                "formation",
                service["formation_code"],
                f"formation {service['formation_code']} for"
                f" {service['code']} is {service['formation_status']},"
                " not ready",
            )
    return services


def _expiry_caution(
    out: _Collector, ref: str, what: str, expires: str | None, on: date
) -> None:
    if expires is None:
        return
    when = date.fromisoformat(expires)
    if on <= when <= on + timedelta(days=EXPIRY_CAUTION_DAYS):
        out.add(
            "stock",
            "caution",
            "stock",
            ref,
            f"{ref} {what} expires {expires}, within" f" {EXPIRY_CAUTION_DAYS} days",
        )


def _stock_checks(
    store: Store, on: date, services: list[dict[str, Any]], out: _Collector
) -> None:
    loco_ids = {int(s["locomotive_id"]) for s in services}
    for loco_id in sorted(loco_ids):
        loco = store.one("SELECT * FROM locomotives WHERE id = ?", (loco_id,))
        if loco is None:
            continue
        for reason in locomotive_fitness(loco, on):
            out.add(
                "stock",
                "blocker",
                "locomotive",
                loco["number"],
                f"locomotive {loco['number']}: {reason}",
            )
        _expiry_caution(
            out, loco["number"], "boiler certificate", loco["boiler_cert_expires"], on
        )
        _expiry_caution(out, loco["number"], "exam", loco["exam_due"], on)
        exam = store.one(
            "SELECT result FROM ftr_exams WHERE locomotive_id = ?"
            " AND exam_date <= ? AND valid_until >= ?"
            " ORDER BY exam_date DESC, exam_min DESC, id DESC LIMIT 1",
            (loco_id, on.isoformat(), on.isoformat()),
        )
        if exam is None:
            out.add(
                "stock",
                "blocker",
                "locomotive",
                loco["number"],
                f"locomotive {loco['number']} has no fitness-to-run"
                " exam covering this day",
            )
        elif exam["result"] == "fail":
            out.add(
                "stock",
                "blocker",
                "locomotive",
                loco["number"],
                f"locomotive {loco['number']} failed its latest" " fitness-to-run exam",
            )
        elif exam["result"] == "conditional":
            out.add(
                "stock",
                "caution",
                "locomotive",
                loco["number"],
                f"locomotive {loco['number']} is on a conditional"
                " fitness-to-run pass",
            )
    formation_ids = sorted({int(s["formation_id"]) for s in services})
    for formation_id in formation_ids:
        vehicles = store.all(
            "SELECT v.* FROM formation_vehicles fv"
            " JOIN vehicles v ON v.id = fv.vehicle_id"
            " WHERE fv.formation_id = ? ORDER BY fv.position",
            (formation_id,),
        )
        for vehicle in vehicles:
            for reason in vehicle_fitness(vehicle, on):
                out.add(
                    "stock",
                    "blocker",
                    "vehicle",
                    vehicle["number"],
                    f"vehicle {vehicle['number']}: {reason}",
                )
            _expiry_caution(out, vehicle["number"], "exam", vehicle["exam_due"], on)
    defects = store.all(
        "SELECT d.*, l.number AS loco_number, v.number AS vehicle_number"
        " FROM defects d"
        " LEFT JOIN locomotives l ON l.id = d.locomotive_id"
        " LEFT JOIN vehicles v ON v.id = d.vehicle_id"
        " WHERE d.status IN ('open', 'in_progress')"
        " ORDER BY d.severity, d.id"
    )
    in_use = {str(s["locomotive_id"]) for s in services}
    for defect in defects:
        ref = defect["loco_number"] or defect["vehicle_number"] or "?"
        on_today = (
            defect["locomotive_id"] is not None
            and str(defect["locomotive_id"]) in in_use
        )
        if defect["severity"] in ("major", "safety") and on_today:
            out.add(
                "stock",
                "blocker",
                "defect",
                ref,
                f"{defect['severity']} defect on {ref}:" f" {defect['title']}",
            )
        elif defect["severity"] == "safety":
            out.add(
                "stock",
                "caution",
                "defect",
                ref,
                f"safety defect open on {ref} (not rostered today):"
                f" {defect['title']}",
            )


def _crew_checks(
    store: Store, on: date, services: list[dict[str, Any]], out: _Collector
) -> None:
    for service in services:
        loco = store.one(
            "SELECT kind FROM locomotives WHERE id = ?",
            (service["locomotive_id"],),
        )
        required = STEAM_ROLES if loco and loco["kind"] == "steam" else REQUIRED_ROLES
        crew = store.all(
            "SELECT r.role, p.code, p.name, p.status AS person_status"
            " FROM roster_assignments r JOIN people p ON p.id = r.person_id"
            " WHERE r.service_id = ? AND r.status IN ('assigned', 'confirmed')",
            (service["id"],),
        )
        by_role = {row["role"]: row for row in crew}
        for role in required:
            if role not in by_role:
                out.add(
                    "crew",
                    "blocker",
                    "service",
                    service["code"],
                    f"service {service['code']} has no {role} rostered",
                )
        for row in crew:
            if row["person_status"] != "active":
                out.add(
                    "crew",
                    "blocker",
                    "person",
                    row["code"],
                    f"{row['name']} ({row['code']}) is"
                    f" {row['person_status']} but rostered as"
                    f" {row['role']} on {service['code']}",
                )
            competency = store.one(
                "SELECT expires_on FROM competencies"
                " JOIN people p ON p.id = competencies.person_id"
                " WHERE p.code = ? AND competencies.role = ?"
                " ORDER BY expires_on DESC LIMIT 1",
                (row["code"], row["role"]),
            )
            if competency is None:
                out.add(
                    "crew",
                    "blocker",
                    "person",
                    row["code"],
                    f"{row['name']} has no {row['role']} competency"
                    f" on record ({service['code']})",
                )
            elif date.fromisoformat(competency["expires_on"]) < on:
                out.add(
                    "crew",
                    "blocker",
                    "person",
                    row["code"],
                    f"{row['name']}'s {row['role']} competency"
                    f" expired {competency['expires_on']}"
                    f" ({service['code']})",
                )
            elif date.fromisoformat(competency["expires_on"]) <= on + timedelta(
                days=EXPIRY_CAUTION_DAYS
            ):
                out.add(
                    "crew",
                    "caution",
                    "person",
                    row["code"],
                    f"{row['name']}'s {row['role']} competency"
                    f" expires {competency['expires_on']}",
                )


def _infrastructure_checks(store: Store, on: date, out: _Collector) -> None:
    possessions = store.all(
        "SELECT p.*, s.code AS section_code FROM possessions p"
        " JOIN sections s ON s.id = p.section_id"
        " WHERE p.possession_date = ? AND p.status IN ('planned', 'active')"
        " ORDER BY p.starts_min",
        (on.isoformat(),),
    )
    for possession in possessions:
        clash = store.one(
            "SELECT COUNT(*) AS n FROM services sv"
            " JOIN sections sec ON sec.id = ?"
            " JOIN stations a ON a.id = sv.from_station_id"
            " JOIN stations b ON b.id = sv.to_station_id"
            " JOIN stations sa ON sa.id = sec.from_station_id"
            " JOIN stations sb ON sb.id = sec.to_station_id"
            " WHERE sv.service_date = ?"
            " AND sv.status IN ('planned', 'confirmed')"
            " AND sv.depart_min < ? AND sv.arrive_min > ?"
            " AND MIN(a.milepost_m, b.milepost_m)"
            "     < MAX(sa.milepost_m, sb.milepost_m)"
            " AND MAX(a.milepost_m, b.milepost_m)"
            "     > MIN(sa.milepost_m, sb.milepost_m)",
            (
                possession["section_id"],
                on.isoformat(),
                possession["ends_min"],
                possession["starts_min"],
            ),
        )
        n = int(clash["n"]) if clash else 0
        if n:
            out.add(
                "infrastructure",
                "blocker",
                "section",
                possession["section_code"],
                f"possession of {possession['section_code']}"
                f" overlaps {n} live service(s):"
                f" {possession['reason']}",
            )
        else:
            out.add(
                "infrastructure",
                "info",
                "section",
                possession["section_code"],
                f"possession of {possession['section_code']}"
                " does not overlap any live service",
            )
    faults = store.all(
        "SELECT f.*, c.code AS crossing_code FROM crossing_faults f"
        " JOIN crossings c ON c.id = f.crossing_id"
        " WHERE f.status = 'open'"
        " ORDER BY f.severity, f.id"
    )
    for fault in faults:
        severity = "blocker" if fault["severity"] == "stop" else "caution"
        out.add(
            "infrastructure",
            severity,
            "crossing",
            fault["crossing_code"],
            f"{fault['severity']} crossing fault at"
            f" {fault['crossing_code']}: {fault['description']}",
        )
    overdue = store.all(
        "SELECT i.*, s.code AS section_code, st.code AS station_code"
        " FROM inspections i"
        " LEFT JOIN sections s ON s.id = i.section_id"
        " LEFT JOIN stations st ON st.id = i.station_id"
        " WHERE i.next_due IS NOT NULL AND i.next_due < ?"
        " AND i.id = (SELECT MAX(id) FROM inspections"
        "             WHERE COALESCE(section_id, -1)"
        "                   = COALESCE(i.section_id, -1)"
        "               AND COALESCE(station_id, -1)"
        "                   = COALESCE(i.station_id, -1)"
        "               AND kind = i.kind)"
        " ORDER BY i.next_due",
        (on.isoformat(),),
    )
    for inspection in overdue:
        ref = inspection["section_code"] or inspection["station_code"] or "?"
        out.add(
            "infrastructure",
            "caution",
            "inspection",
            ref,
            f"{inspection['kind']} inspection at {ref} was due"
            f" {inspection['next_due']}",
        )


def _weather_and_notice_checks(
    store: Store, on: date, services: list[dict[str, Any]], out: _Collector
) -> None:
    restrictions = store.all(
        "SELECT r.*, s.code AS section_code FROM weather_restrictions r"
        " JOIN sections s ON s.id = r.section_id"
        " WHERE r.status = 'imposed' AND r.starts_on <= ?"
        " AND (r.ends_on IS NULL OR r.ends_on >= ?)"
        " ORDER BY r.id",
        (on.isoformat(), on.isoformat()),
    )
    for restriction in restrictions:
        if restriction["kind"] == "closure":
            out.add(
                "weather",
                "blocker",
                "section",
                restriction["section_code"],
                f"{restriction['section_code']} is closed:"
                f" {restriction['cause']} ({restriction['reason']})",
            )
        else:
            out.add(
                "weather",
                "caution",
                "section",
                restriction["section_code"],
                f"{restriction['section_code']} limited to"
                f" {restriction['max_speed_kmh']} km/h:"
                f" {restriction['cause']}",
            )
    notices = store.all(
        "SELECT * FROM operating_notices WHERE status = 'issued'"
        " AND valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?)"
        " ORDER BY severity, code",
        (on.isoformat(), on.isoformat()),
    )
    rostered = {
        int(row["person_id"])
        for row in store.all(
            "SELECT DISTINCT r.person_id FROM roster_assignments r"
            " JOIN services s ON s.id = r.service_id"
            " WHERE s.service_date = ?"
            " AND r.status IN ('assigned', 'confirmed')",
            (on.isoformat(),),
        )
    }
    for notice in notices:
        acked = {
            int(row["person_id"])
            for row in store.all(
                "SELECT person_id FROM notice_acknowledgements" " WHERE notice_id = ?",
                (notice["id"],),
            )
        }
        missing = rostered - acked
        if missing and notice["severity"] == "safety_critical":
            out.add(
                "notices",
                "blocker",
                "notice",
                notice["code"],
                f"{len(missing)} rostered crew have not acknowledged"
                f" {notice['severity']} notice {notice['code']}:"
                f" {notice['title']}",
            )
        elif missing:
            out.add(
                "notices",
                "caution",
                "notice",
                notice["code"],
                f"{len(missing)} rostered crew have not acknowledged"
                f" notice {notice['code']}: {notice['title']}",
            )
    if services:
        booked = store.one(
            "SELECT COALESCE(SUM(party_size), 0) AS n FROM bookings"
            " WHERE service_id IN (SELECT id FROM services"
            "                      WHERE service_date = ?)"
            " AND status IN ('reserved', 'paid', 'checked_in')",
            (on.isoformat(),),
        )
        n = int(booked["n"]) if booked else 0
        out.add(
            "passengers",
            "info",
            "day",
            on.isoformat(),
            f"{n} booked passenger(s) across" f" {len(services)} live service(s)",
        )


def assess(store: Store, actor: str, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        day = get_day(store, ref)
        if day["status"] not in ("draft", "assessed"):
            raise ConflictError(
                f"operating day {day['code']} is {day['status']};"
                " its assessment is frozen"
            )
        on = date.fromisoformat(day["day_date"])
        out = _Collector()
        services = _service_checks(store, on, out)
        _stock_checks(store, on, services, out)
        _crew_checks(store, on, services, out)
        _infrastructure_checks(store, on, out)
        _weather_and_notice_checks(store, on, services, out)
        accepted = {
            (row["category"], row["entity_ref"], row["message"])
            for row in store.all(
                "SELECT category, entity_ref, message FROM readiness_checks"
                " WHERE operating_day_id = ? AND status = 'accepted'",
                (day["id"],),
            )
        }
        store.execute(
            "DELETE FROM readiness_checks WHERE operating_day_id = ?"
            " AND status <> 'accepted'",
            (day["id"],),
        )
        for category, severity, kind, entity_ref, message in out.rows:
            if (category, entity_ref, message) in accepted:
                continue
            store.execute(
                "INSERT INTO readiness_checks (operating_day_id, category,"
                " severity, entity_kind, entity_ref, message, status,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, 'open', ?)",
                (day["id"], category, severity, kind, entity_ref, message, now_iso()),
            )
        # Accepted cautions whose cause has gone are history, not
        # current evidence; drop them so the verdict stays honest.
        live = {(c, r, m) for c, _s, _k, r, m in out.rows}
        for row in store.all(
            "SELECT id, category, entity_ref, message FROM readiness_checks"
            " WHERE operating_day_id = ? AND status = 'accepted'",
            (day["id"],),
        ):
            if (row["category"], row["entity_ref"], row["message"]) not in live:
                store.execute("DELETE FROM readiness_checks WHERE id = ?", (row["id"],))
        view = _view(store, day)
        if view["open_counts"]["blocker"]:
            verdict = "not_ready"
        elif view["open_counts"]["caution"]:
            verdict = "ready_with_cautions"
        else:
            verdict = "ready"
        store.execute(
            "UPDATE operating_days SET status = 'assessed', verdict = ?,"
            " assessed_at = ? WHERE id = ?",
            (verdict, now_iso(), day["id"]),
        )
        store.audit(
            actor,
            "operating_day.assess",
            "operating_day",
            day["id"],
            {"code": day["code"], "verdict": verdict, "open": view["open_counts"]},
        )
        return _view(store, get_day(store, day["id"]))


def accept_check(
    store: Store, actor: str, ref: str | int, check_id: int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="acceptance note", max_len=300)
    with store.write():
        day = get_day(store, ref)
        if day["status"] != "assessed":
            raise ConflictError(
                f"operating day {day['code']} is {day['status']};"
                " assess it before accepting checks"
            )
        check = store.one(
            "SELECT * FROM readiness_checks WHERE id = ?" " AND operating_day_id = ?",
            (check_id, day["id"]),
        )
        if check is None:
            raise NotFoundError(f"no check {check_id} on operating day {day['code']}")
        if check["severity"] == "blocker":
            raise ConflictError(
                "a blocker cannot be accepted away; fix it or stand" " the day down"
            )
        if check["status"] != "open":
            raise ConflictError(f"check {check_id} is already {check['status']}")
        store.execute(
            "UPDATE readiness_checks SET status = 'accepted',"
            " accepted_by = ?, accepted_note = ? WHERE id = ?",
            (actor, note, check_id),
        )
        store.audit(
            actor,
            "operating_day.accept",
            "operating_day",
            day["id"],
            {"check_id": check_id, "note": note},
        )
        return _view(store, get_day(store, day["id"]))


def sign_off(store: Store, actor: str, ref: str | int) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        day = get_day(store, ref)
        check_transition("operating day", day["status"], "signed_off", STATUSES)
        view = _view(store, day)
        if view["open_counts"]["blocker"]:
            raise ConflictError(
                f"{view['open_counts']['blocker']} blocker(s) still open;"
                " the day cannot be signed off"
            )
        if view["open_counts"]["caution"]:
            raise ConflictError(
                f"{view['open_counts']['caution']} caution(s) neither"
                " fixed nor accepted"
            )
        store.execute(
            "UPDATE operating_days SET status = 'signed_off',"
            " signed_off_by = ?, signed_off_at = ? WHERE id = ?",
            (actor, now_iso(), day["id"]),
        )
        store.audit(
            actor,
            "operating_day.sign_off",
            "operating_day",
            day["id"],
            {"code": day["code"], "verdict": day["verdict"]},
        )
        return _view(store, get_day(store, day["id"]))


def stand_down(
    store: Store, actor: str, ref: str | int, *, note: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    note = require_text(note, what="stand-down reason", max_len=300)
    with store.write():
        day = get_day(store, ref)
        check_transition("operating day", day["status"], "stood_down", STATUSES)
        store.execute(
            "UPDATE operating_days SET status = 'stood_down', note = ?" " WHERE id = ?",
            (note, day["id"]),
        )
        store.audit(
            actor,
            "operating_day.stand_down",
            "operating_day",
            day["id"],
            {"code": day["code"], "note": note},
        )
        return _view(store, get_day(store, day["id"]))


def show(store: Store, ref: str | int) -> dict[str, Any]:
    return _view(store, get_day(store, ref))


def list_days(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(sorted(STATUSES))}")
    sql = "SELECT * FROM operating_days"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY day_date DESC, id DESC"
    return [_view(store, row) for row in store.all(sql, params)]


def readiness_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    days = store.all(
        "SELECT * FROM operating_days WHERE day_date BETWEEN ? AND ?"
        " ORDER BY day_date",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_status: dict[str, int] = {}
    by_verdict: dict[str, int] = {}
    blockers_by_category: dict[str, int] = {}
    for day in days:
        by_status[day["status"]] = by_status.get(day["status"], 0) + 1
        if day["verdict"]:
            by_verdict[day["verdict"]] = by_verdict.get(day["verdict"], 0) + 1
        for row in store.all(
            "SELECT category, COUNT(*) AS n FROM readiness_checks"
            " WHERE operating_day_id = ? AND severity = 'blocker'"
            " GROUP BY category",
            (day["id"],),
        ):
            blockers_by_category[row["category"]] = blockers_by_category.get(
                row["category"], 0
            ) + int(row["n"])
    return {
        "from_date": from_date.isoformat(),
        "to_date": to_date.isoformat(),
        "days": len(days),
        "by_status": by_status,
        "by_verdict": by_verdict,
        "blockers_by_category": blockers_by_category,
        "signed_off": by_status.get("signed_off", 0),
        "stood_down": by_status.get("stood_down", 0),
    }
