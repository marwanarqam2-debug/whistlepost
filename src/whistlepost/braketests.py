"""Brake continuity and leakage tests: proof the train can stop.

Before a heritage train moves, the guard and driver prove the
vacuum brake: the locomotive creates vacuum, the train pipe holds
it, and every vehicle's brake cylinder answers.  This book records
that proof per locomotive -- the vacuum created and held, in
deci-inches of mercury so the arithmetic stays integer-exact --
and derives the verdict from published limits rather than letting
the tester declare it: a continuity test must create at least
21.0 inHg and leak no more than 0.3 inHg a minute, a leakage test
is stricter about the leak, and a full test additionally names
every vehicle checked, piston travel and handbrake included.

A failure is not a shrug.  It places a restriction on the
locomotive -- one live restriction at a time, so responsibility is
never duplicated -- and only a later passing *full* test lifts
it: a quick continuity pass after a failure proves the pipe, not
the train.  The report answers the questions the shed asks each
morning: which locomotives are restricted, which have no passing
test inside the validity window, and how the fleet's pass rate
is trending.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person, require_active_person
from .errors import ConflictError, ValidationError
from .lookups import child_rows, person_code, rows_by_id
from .mutations import require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, get_record, next_code, now_iso
from .values import require_choice, require_int_range, require_text

TEST_KINDS = ("continuity", "leakage", "full")
RESULTS = ("pass", "fail")

# kind -> (minimum vacuum created, maximum leak) in deci-inHg and
# deci-inHg per minute.  A full test is judged as continuity plus
# the per-vehicle checks; a leakage test trades a lower creation
# floor for a tighter leak limit over a longer hold.
LIMITS: dict[str, tuple[int, int]] = {
    "continuity": (210, 3),
    "leakage": (200, 2),
    "full": (210, 3),
}
DEFAULT_VALIDITY_DAYS = 14
MAX_PISTON_TRAVEL_MM = 180


def get_test(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "brake_tests", ref, "brake test")


def get_restriction(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "brake_restrictions", ref, "brake restriction")


def _leakage_deci_per_minute(row: dict[str, Any]) -> int:
    """Leak rate in deci-inHg/min, rounded up so it never flatters."""
    drop = int(row["created_deci"]) - int(row["held_deci"])
    held = int(row["held_minutes"])
    return -(-drop // held)


def _failure_reasons(
    store: Store, row: dict[str, Any], vehicles: list[dict[str, Any]]
) -> list[str]:
    minimum, max_leak = LIMITS[str(row["kind"])]
    reasons: list[str] = []
    if int(row["created_deci"]) < minimum:
        reasons.append(
            f"created {int(row['created_deci']) / 10:.1f} inHg,"
            f" below the {minimum / 10:.1f} inHg floor"
        )
    leak = _leakage_deci_per_minute(row)
    if leak > max_leak:
        reasons.append(
            f"leaked {leak / 10:.1f} inHg/min,"
            f" above the {max_leak / 10:.1f} inHg/min limit"
        )
    for vehicle in vehicles:
        if not vehicle["cylinder_ok"]:
            reasons.append(f"{vehicle['vehicle']} brake cylinder did not answer")
        if not vehicle["handbrake_ok"]:
            reasons.append(f"{vehicle['vehicle']} handbrake did not hold")
        if int(vehicle["piston_travel_mm"]) > MAX_PISTON_TRAVEL_MM:
            reasons.append(
                f"{vehicle['vehicle']} piston travel"
                f" {vehicle['piston_travel_mm']}mm exceeds"
                f" {MAX_PISTON_TRAVEL_MM}mm"
            )
    return reasons


def _vehicle_views(store: Store, test_id: int) -> list[dict[str, Any]]:
    rows = child_rows(store, "brake_test_vehicles", "test_id", test_id, "id")
    vehicles = rows_by_id(store, "vehicles", [int(r["vehicle_id"]) for r in rows])
    return [
        {
            "vehicle": vehicles[int(r["vehicle_id"])]["number"],
            "piston_travel_mm": r["piston_travel_mm"],
            "cylinder_ok": bool(r["cylinder_ok"]),
            "handbrake_ok": bool(r["handbrake_ok"]),
        }
        for r in rows
    ]


def _test_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    vehicles = _vehicle_views(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "tester": person_code(store, row["tester_id"]),
        "kind": row["kind"],
        "on": row["on_date"],
        "vehicles_count": row["vehicles_count"],
        "created_inhg": int(row["created_deci"]) / 10,
        "held_inhg": int(row["held_deci"]) / 10,
        "held_minutes": row["held_minutes"],
        "leakage_inhg_per_minute": _leakage_deci_per_minute(row) / 10,
        "result": row["result"],
        "failure_reasons": _failure_reasons(store, row, vehicles),
        "vehicles": vehicles,
        "notes": row["notes"],
    }


def _restriction_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    loco = get_locomotive(store, int(row["locomotive_id"]))
    placed = get_test(store, int(row["test_id"]))
    lifted = (
        get_test(store, int(row["lifted_by_test_id"]))
        if row["lifted_by_test_id"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "locomotive": loco["number"],
        "status": row["status"],
        "placed_by_test": placed["code"],
        "placed_on": row["placed_on"],
        "reason": row["reason"],
        "lifted_by_test": lifted["code"] if lifted else None,
        "lifted_on": row["lifted_on"],
    }


def _live_restriction(store: Store, locomotive_id: int) -> dict[str, Any] | None:
    return store.one(
        "SELECT * FROM brake_restrictions"
        " WHERE locomotive_id = ? AND status = 'active'",
        (locomotive_id,),
    )


def record_test(
    store: Store,
    actor: str | None,
    locomotive_ref: str | int,
    *,
    tester_ref: str | int,
    kind: str,
    vehicles_count: int,
    created_deci: int,
    held_deci: int,
    held_minutes: int,
    vehicle_checks: list[dict[str, Any]] | None = None,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a brake test; the verdict is derived, never declared.

    A failure places (or keeps) the locomotive's restriction; a
    passing full test lifts it.  Vehicle checks are mandatory for
    a full test and must name exactly ``vehicles_count`` vehicles,
    each once.
    """
    actor = require_actor(actor)
    on = on or date.today()
    require_choice(kind, TEST_KINDS, "brake test kind")
    require_int_range(vehicles_count, what="vehicles count", low=0, high=60)
    require_int_range(created_deci, what="created vacuum", low=0, high=300)
    require_int_range(held_deci, what="held vacuum", low=0, high=300)
    require_int_range(held_minutes, what="held minutes", low=1, high=120)
    if held_deci > created_deci:
        raise ValidationError(
            "held vacuum cannot exceed created vacuum;"
            " the pipe only loses vacuum while it holds"
        )
    checks = vehicle_checks or []
    if kind == "full" and not checks:
        raise ValidationError(
            "a full brake test names every vehicle checked;"
            " use continuity for a pipe-only proof"
        )
    if checks and len(checks) != vehicles_count:
        raise ValidationError(
            f"{len(checks)} vehicle check(s) for {vehicles_count}"
            " vehicle(s); every vehicle on the train is checked once"
        )
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    with store.write():
        loco = get_locomotive(store, locomotive_ref)
        if loco["status"] == "withdrawn":
            raise ConflictError(
                f"locomotive {loco['number']} is withdrawn;"
                " brake tests are for locomotives that may move"
            )
        tester = get_person(store, tester_ref)
        require_active_person(tester, "brake testing")
        seen: set[int] = set()
        resolved: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for check in checks:
            vehicle = get_vehicle(store, check["vehicle"])
            if int(vehicle["id"]) in seen:
                raise ConflictError(
                    f"vehicle {vehicle['number']} is checked twice" " in one test"
                )
            seen.add(int(vehicle["id"]))
            require_int_range(
                int(check["piston_travel_mm"]),
                what="piston travel mm",
                low=0,
                high=400,
            )
            resolved.append((vehicle, check))
        provisional = {
            "kind": kind,
            "created_deci": created_deci,
            "held_deci": held_deci,
            "held_minutes": held_minutes,
        }
        vehicle_views = [
            {
                "vehicle": vehicle["number"],
                "piston_travel_mm": int(check["piston_travel_mm"]),
                "cylinder_ok": bool(check["cylinder_ok"]),
                "handbrake_ok": bool(check["handbrake_ok"]),
            }
            for vehicle, check in resolved
        ]
        reasons = _failure_reasons(store, provisional, vehicle_views)
        result = "fail" if reasons else "pass"
        code = next_code(store, "brake_tests", "BRT")
        test_id = store.execute(
            "INSERT INTO brake_tests (code, locomotive_id, tester_id,"
            " kind, on_date, vehicles_count, created_deci, held_deci,"
            " held_minutes, result, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                loco["id"],
                tester["id"],
                kind,
                on.isoformat(),
                vehicles_count,
                created_deci,
                held_deci,
                held_minutes,
                result,
                notes,
                now_iso(),
            ),
        )
        for vehicle, check in resolved:
            store.execute(
                "INSERT INTO brake_test_vehicles (test_id, vehicle_id,"
                " piston_travel_mm, cylinder_ok, handbrake_ok)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    test_id,
                    vehicle["id"],
                    int(check["piston_travel_mm"]),
                    1 if check["cylinder_ok"] else 0,
                    1 if check["handbrake_ok"] else 0,
                ),
            )
        restriction = _live_restriction(store, int(loco["id"]))
        restriction_code = restriction["code"] if restriction else None
        if result == "fail" and restriction is None:
            restriction_code = next_code(store, "brake_restrictions", "BRR")
            store.execute(
                "INSERT INTO brake_restrictions (code, locomotive_id,"
                " test_id, reason, placed_on, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    restriction_code,
                    loco["id"],
                    test_id,
                    "; ".join(reasons),
                    on.isoformat(),
                    now_iso(),
                ),
            )
        elif result == "pass" and kind == "full" and restriction is not None:
            store.execute(
                "UPDATE brake_restrictions SET status = 'lifted',"
                " lifted_on = ?, lifted_by_test_id = ? WHERE id = ?",
                (on.isoformat(), test_id, restriction["id"]),
            )
            restriction_code = None
        store.audit(
            actor,
            f"braketest.{result}",
            "brake_test",
            test_id,
            {
                "code": code,
                "locomotive": loco["number"],
                "kind": kind,
                "restriction": restriction_code,
            },
        )
        view = _test_view(store, get_test(store, test_id))
        view["restriction"] = restriction_code
        return view


def show_test(store: Store, ref: str | int) -> dict[str, Any]:
    return _test_view(store, get_test(store, ref))


def list_tests(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    result: str | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    if result is not None:
        require_choice(result, RESULTS, "brake test result")
    require_int_range(limit, what="limit", low=1, high=1000)
    sql = "SELECT * FROM brake_tests"
    clauses: list[str] = []
    params: list[Any] = []
    if locomotive_ref is not None:
        loco = get_locomotive(store, locomotive_ref)
        clauses.append("locomotive_id = ?")
        params.append(loco["id"])
    if result is not None:
        clauses.append("result = ?")
        params.append(result)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY on_date DESC, id DESC LIMIT ?"
    params.append(limit)
    return [_test_view(store, row) for row in store.all(sql, tuple(params))]


def list_restrictions(
    store: Store, *, status: str | None = None
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ("active", "lifted"), "restriction status")
    sql = "SELECT * FROM brake_restrictions"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY placed_on, id"
    return [_restriction_view(store, row) for row in store.all(sql, params)]


def braketest_report(
    store: Store,
    *,
    on: date | None = None,
    validity_days: int = DEFAULT_VALIDITY_DAYS,
) -> dict[str, Any]:
    """Restricted, stale and failing locomotives, and the pass rate."""
    on = on or date.today()
    require_int_range(validity_days, what="validity days", low=1, high=90)
    fresh_from = (on - timedelta(days=validity_days)).isoformat()
    locos = store.all(
        "SELECT * FROM locomotives WHERE status != 'withdrawn'" " ORDER BY number"
    )
    restricted: list[dict[str, Any]] = []
    stale: list[str] = []
    awaiting_retest: list[str] = []
    for loco in locos:
        restriction = _live_restriction(store, int(loco["id"]))
        if restriction is not None:
            restricted.append(_restriction_view(store, restriction))
        latest_pass = store.one(
            "SELECT on_date FROM brake_tests WHERE locomotive_id = ?"
            " AND result = 'pass' ORDER BY on_date DESC, id DESC LIMIT 1",
            (loco["id"],),
        )
        if latest_pass is None or str(latest_pass["on_date"]) < fresh_from:
            stale.append(str(loco["number"]))
        latest = store.one(
            "SELECT result FROM brake_tests WHERE locomotive_id = ?"
            " ORDER BY on_date DESC, id DESC LIMIT 1",
            (loco["id"],),
        )
        if latest is not None and latest["result"] == "fail":
            awaiting_retest.append(str(loco["number"]))
    window = store.all(
        "SELECT result, COUNT(*) AS n FROM brake_tests"
        " WHERE on_date >= ? GROUP BY result",
        (fresh_from,),
    )
    counts = {str(r["result"]): int(r["n"]) for r in window}
    total = sum(counts.values())
    return {
        "on": on.isoformat(),
        "validity_days": validity_days,
        "locomotives": len(locos),
        "restricted": restricted,
        "stale_passes": stale,
        "awaiting_retest": awaiting_retest,
        "tests_in_window": total,
        "passes_in_window": counts.get("pass", 0),
        "pass_rate_percent": (
            round(100.0 * counts.get("pass", 0) / total, 1) if total else None
        ),
    }
