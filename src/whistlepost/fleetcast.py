"""Fleet availability forecast: will enough of the fleet be fit?

The timetable promises two locomotives and four carriages every
Saturday from June to September, but the promise is only as good as
the boiler certificates, exam dates, open defects and workshop
bookings behind it.  This module folds those books into a forecast:
one verdict per asset per week -- available, at risk, or
unavailable -- with the reasons named, so the operating department
can see the week the railway runs out of engines while there is
still time to do something about it.

A forecast is a snapshot, not a live view.  Creating one derives
every line from the books as they stand that day and stores the
lines; publishing freezes it as the version the board was shown.
When the books change, a new forecast is made and ``compare`` names
exactly which asset-weeks moved and in which direction -- drift is
reported, never silently rewritten into the published snapshot.

Verdict rules, in the order they bite:

- withdrawn stock is unavailable for the whole horizon; stored
  stock is at risk (it could be woken, but nobody has promised to);
  stock in maintenance is unavailable until a completed workshop
  job says otherwise, which a forecast cannot assume.
- a boiler certificate or exam that expires before a week starts
  makes that week unavailable; expiring inside the week is at
  risk, because the asset starts the week fit and ends it not.
- an open safety defect is unavailable; an open major defect is
  at risk; minor and deferred defects are named but do not move
  the verdict on their own.
- a planned or in-progress workshop job scheduled inside a week
  puts that week at risk, and an overhaul job makes it
  unavailable: the asset is in pieces, not on the roster.

The weekly summary counts only operational locomotives and
carriages against the requirement the forecast was made with, so a
shortfall week is a number, not an impression.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .errors import ConflictError, NotFoundError, ValidationError
from .lookups import child_rows, rows_by_id
from .mutations import check_transition, require_actor
from .store import Store, get_record, next_code, now_iso
from .values import require_int_range, require_text

VERDICTS = ("available", "at_risk", "unavailable")
STATUSES: dict[str, tuple[str, ...]] = {
    "draft": ("published", "discarded"),
    "published": ("superseded",),
    "superseded": (),
    "discarded": (),
}
MAX_WEEKS = 26
_SEVERITY_RANK = {"available": 0, "at_risk": 1, "unavailable": 2}


def get_forecast(store: Store, ref: str | int) -> dict[str, Any]:
    return get_record(store, "fleet_forecasts", ref, "fleet forecast")


def _worse(current: str, candidate: str) -> str:
    return candidate if _SEVERITY_RANK[candidate] > _SEVERITY_RANK[current] else current


def _papers_verdict(
    verdict: str, reasons: list[str], label: str, expires: date, week: date
) -> str:
    """Fold one expiry date into a week's verdict."""
    week_end = week + timedelta(days=6)
    if expires < week:
        reasons.append(f"{label} expired {expires.isoformat()}")
        return _worse(verdict, "unavailable")
    if expires <= week_end:
        reasons.append(f"{label} expires {expires.isoformat()} inside this week")
        return _worse(verdict, "at_risk")
    return verdict


def _asset_week(
    asset: dict[str, Any],
    *,
    kind: str,
    week: date,
    defects: list[dict[str, Any]],
    jobs: list[dict[str, Any]],
) -> tuple[str, list[str]]:
    """Verdict and reasons for one asset in one forecast week."""
    reasons: list[str] = []
    status = str(asset["status"])
    if status == "withdrawn":
        return "unavailable", ["withdrawn from stock"]
    verdict = "available"
    if status == "maintenance":
        verdict = "unavailable"
        reasons.append("in maintenance; no return date is promised")
    elif status == "stored":
        verdict = "at_risk"
        reasons.append("stored; would need waking and an exam")
    if kind == "locomotive" and asset["boiler_cert_expires"]:
        verdict = _papers_verdict(
            verdict,
            reasons,
            "boiler certificate",
            date.fromisoformat(str(asset["boiler_cert_expires"])),
            week,
        )
    verdict = _papers_verdict(
        verdict,
        reasons,
        "exam",
        date.fromisoformat(str(asset["exam_due"])),
        week,
    )
    for defect in defects:
        severity = str(defect["severity"])
        if defect["status"] == "deferred":
            reasons.append(f"deferred {severity} defect: {defect['title']}")
        elif severity == "safety":
            verdict = _worse(verdict, "unavailable")
            reasons.append(f"open safety defect: {defect['title']}")
        elif severity == "major":
            verdict = _worse(verdict, "at_risk")
            reasons.append(f"open major defect: {defect['title']}")
        else:
            reasons.append(f"open minor defect: {defect['title']}")
    week_end = week + timedelta(days=6)
    for job in jobs:
        scheduled = date.fromisoformat(str(job["scheduled_on"]))
        if week <= scheduled <= week_end:
            if job["kind"] == "overhaul":
                verdict = _worse(verdict, "unavailable")
                reasons.append(
                    f"overhaul job '{job['title']}' scheduled"
                    f" {scheduled.isoformat()}"
                )
            else:
                verdict = _worse(verdict, "at_risk")
                reasons.append(
                    f"{job['kind']} job '{job['title']}' scheduled"
                    f" {scheduled.isoformat()}"
                )
    return verdict, reasons


def _derive_lines(store: Store, from_date: date, weeks: int) -> list[dict[str, Any]]:
    """Every asset-week verdict, derived from the books as they stand.

    Defects and workshop jobs are fetched for the whole fleet in
    two queries and grouped in memory; the derivation itself is a
    pure fold over those rows, so a forecast of any size costs a
    constant number of queries.
    """
    locomotives = store.all("SELECT * FROM locomotives ORDER BY number")
    vehicles = store.all("SELECT * FROM vehicles ORDER BY number")
    defects: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in store.all(
        "SELECT * FROM defects WHERE status IN ('open', 'in_progress', 'deferred')"
        " ORDER BY id"
    ):
        kind = "locomotive" if row["locomotive_id"] is not None else "vehicle"
        asset_id = int(row["locomotive_id"] or row["vehicle_id"])
        defects.setdefault((kind, asset_id), []).append(row)
    jobs: dict[tuple[str, int], list[dict[str, Any]]] = {}
    for row in store.all(
        "SELECT * FROM workshop_jobs WHERE status IN ('planned', 'in_progress')"
        " ORDER BY scheduled_on, id"
    ):
        kind = "locomotive" if row["locomotive_id"] is not None else "vehicle"
        asset_id = int(row["locomotive_id"] or row["vehicle_id"])
        jobs.setdefault((kind, asset_id), []).append(row)
    lines: list[dict[str, Any]] = []
    assets = [("locomotive", row) for row in locomotives] + [
        ("vehicle", row) for row in vehicles
    ]
    for kind, asset in assets:
        for offset in range(weeks):
            week = from_date + timedelta(days=7 * offset)
            verdict, reasons = _asset_week(
                asset,
                kind=kind,
                week=week,
                defects=defects.get((kind, int(asset["id"])), []),
                jobs=jobs.get((kind, int(asset["id"])), []),
            )
            lines.append(
                {
                    "asset_kind": kind,
                    "asset_id": int(asset["id"]),
                    "asset_number": str(asset["number"]),
                    "asset_class": (
                        str(asset["kind"]) if kind == "vehicle" else "locomotive"
                    ),
                    "week_start": week.isoformat(),
                    "verdict": verdict,
                    "reasons": reasons,
                }
            )
    return lines


def _summary(
    lines: list[dict[str, Any]],
    *,
    from_date: date,
    weeks: int,
    required_locomotives: int,
    required_carriages: int,
) -> list[dict[str, Any]]:
    """Per-week counts against the requirement the forecast carries."""
    summary = []
    for offset in range(weeks):
        week = (from_date + timedelta(days=7 * offset)).isoformat()
        in_week = [line for line in lines if line["week_start"] == week]
        locos = [line for line in in_week if line["asset_kind"] == "locomotive"]
        carriages = [
            line
            for line in in_week
            if line["asset_kind"] == "vehicle" and line["asset_class"] == "carriage"
        ]
        loco_available = sum(1 for line in locos if line["verdict"] == "available")
        carriage_available = sum(
            1 for line in carriages if line["verdict"] == "available"
        )
        summary.append(
            {
                "week_start": week,
                "locomotives": {
                    verdict: sum(1 for line in locos if line["verdict"] == verdict)
                    for verdict in VERDICTS
                },
                "carriages": {
                    verdict: sum(1 for line in carriages if line["verdict"] == verdict)
                    for verdict in VERDICTS
                },
                "required_locomotives": required_locomotives,
                "required_carriages": required_carriages,
                "locomotive_shortfall": max(0, required_locomotives - loco_available),
                "carriage_shortfall": max(0, required_carriages - carriage_available),
                "short": (
                    loco_available < required_locomotives
                    or carriage_available < required_carriages
                ),
            }
        )
    return summary


def _forecast_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    stored = child_rows(
        store, "fleet_forecast_lines", "forecast_id", int(row["id"]), "week_start, id"
    )
    numbers: dict[tuple[str, int], str] = {}
    for kind, table in (("locomotive", "locomotives"), ("vehicle", "vehicles")):
        ids = [
            int(line["locomotive_id"] or line["vehicle_id"])
            for line in stored
            if line["asset_kind"] == kind
        ]
        for asset_id, asset in rows_by_id(store, table, ids).items():
            numbers[(kind, asset_id)] = str(asset["number"])
    lines = []
    for line in stored:
        asset_id = int(line["locomotive_id"] or line["vehicle_id"])
        lines.append(
            {
                "asset_kind": line["asset_kind"],
                "asset_id": asset_id,
                "asset_number": numbers.get((str(line["asset_kind"]), asset_id)),
                "asset_class": line["asset_class"],
                "week_start": line["week_start"],
                "verdict": line["verdict"],
                "reasons": [r for r in str(line["reasons"]).split("\n") if r],
            }
        )
    from_date = date.fromisoformat(str(row["from_date"]))
    summary = _summary(
        lines,
        from_date=from_date,
        weeks=int(row["weeks"]),
        required_locomotives=int(row["required_locomotives"]),
        required_carriages=int(row["required_carriages"]),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "status": row["status"],
        "from_date": row["from_date"],
        "weeks": row["weeks"],
        "to_date": (from_date + timedelta(days=7 * int(row["weeks"]) - 1)).isoformat(),
        "required_locomotives": row["required_locomotives"],
        "required_carriages": row["required_carriages"],
        "notes": row["notes"],
        "published_at": row["published_at"],
        "short_weeks": [week["week_start"] for week in summary if week["short"]],
        "summary": summary,
        "lines": lines,
    }


def create_forecast(
    store: Store,
    actor: str | None,
    *,
    from_date: date,
    weeks: int,
    required_locomotives: int,
    required_carriages: int,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_int_range(weeks, what="weeks", low=1, high=MAX_WEEKS)
    require_int_range(required_locomotives, what="required locomotives", low=0, high=50)
    require_int_range(required_carriages, what="required carriages", low=0, high=200)
    if required_locomotives == 0 and required_carriages == 0:
        raise ValidationError(
            "a forecast against no requirement proves nothing;"
            " name the locomotives or carriages the timetable needs"
        )
    notes = require_text(notes, what="notes", max_len=500) if notes.strip() else ""
    with store.write():
        lines = _derive_lines(store, from_date, weeks)
        if not lines:
            raise ConflictError("the fleet book is empty; there is nothing to forecast")
        code = next_code(store, "fleet_forecasts", "FC")
        forecast_id = store.execute(
            "INSERT INTO fleet_forecasts (code, from_date, weeks,"
            " required_locomotives, required_carriages, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                from_date.isoformat(),
                weeks,
                required_locomotives,
                required_carriages,
                notes,
                now_iso(),
            ),
        )
        for line in lines:
            store.execute(
                "INSERT INTO fleet_forecast_lines (forecast_id, asset_kind,"
                " locomotive_id, vehicle_id, asset_class, week_start,"
                " verdict, reasons) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    forecast_id,
                    line["asset_kind"],
                    line["asset_id"] if line["asset_kind"] == "locomotive" else None,
                    line["asset_id"] if line["asset_kind"] == "vehicle" else None,
                    line["asset_class"],
                    line["week_start"],
                    line["verdict"],
                    "\n".join(line["reasons"]),
                ),
            )
        store.audit(
            actor,
            "fleetcast.create",
            "fleet_forecast",
            forecast_id,
            {"code": code, "from_date": from_date.isoformat(), "weeks": weeks},
        )
        return _forecast_view(store, get_forecast(store, forecast_id))


def show_forecast(store: Store, ref: str | int) -> dict[str, Any]:
    return _forecast_view(store, get_forecast(store, ref))


def list_forecasts(store: Store, *, status: str | None = None) -> list[dict[str, Any]]:
    if status is not None and status not in STATUSES:
        raise ValidationError(f"status must be one of {', '.join(STATUSES)}")
    sql = "SELECT * FROM fleet_forecasts"
    params: tuple[Any, ...] = ()
    if status is not None:
        sql += " WHERE status = ?"
        params = (status,)
    sql += " ORDER BY from_date, id"
    views = []
    for row in store.all(sql, params):
        view = _forecast_view(store, row)
        view.pop("lines")
        views.append(view)
    return views


def set_forecast_status(
    store: Store, actor: str | None, ref: str | int, status: str
) -> dict[str, Any]:
    """Publish, supersede or discard a forecast.

    Publishing supersedes any other published forecast for the same
    start date in the same transaction: the board is shown one
    current forecast per horizon, and the replaced one stays on the
    book as superseded rather than vanishing.
    """
    actor = require_actor(actor)
    with store.write():
        row = get_forecast(store, ref)
        check_transition("fleet forecast", str(row["status"]), status, STATUSES)
        if status == "published":
            for other in store.all(
                "SELECT id, code FROM fleet_forecasts WHERE status = 'published'"
                " AND from_date = ? AND id <> ?",
                (row["from_date"], row["id"]),
            ):
                store.execute(
                    "UPDATE fleet_forecasts SET status = 'superseded'" " WHERE id = ?",
                    (other["id"],),
                )
                store.audit(
                    actor,
                    "fleetcast.supersede",
                    "fleet_forecast",
                    int(other["id"]),
                    {"code": other["code"], "by": row["code"]},
                )
            store.execute(
                "UPDATE fleet_forecasts SET status = 'published',"
                " published_at = ? WHERE id = ?",
                (now_iso(), row["id"]),
            )
        else:
            store.execute(
                "UPDATE fleet_forecasts SET status = ? WHERE id = ?",
                (status, row["id"]),
            )
        store.audit(
            actor,
            f"fleetcast.{status}",
            "fleet_forecast",
            int(row["id"]),
            {"code": row["code"], "from": row["status"]},
        )
        return _forecast_view(store, get_forecast(store, int(row["id"])))


def compare_forecasts(
    store: Store, older_ref: str | int, newer_ref: str | int
) -> dict[str, Any]:
    """Name every asset-week whose verdict moved between two forecasts.

    Only weeks and assets present in both snapshots are compared;
    assets that joined or left the fleet book between the two are
    named separately, because a new locomotive is not an
    improvement in an old one's health.
    """
    older = _forecast_view(store, get_forecast(store, older_ref))
    newer = _forecast_view(store, get_forecast(store, newer_ref))
    if older["code"] == newer["code"]:
        raise ValidationError("a forecast compared with itself never drifts")
    if older["from_date"] != newer["from_date"] or older["weeks"] != newer["weeks"]:
        raise ConflictError(
            "forecasts over different horizons cannot be compared:"
            f" {older['code']} covers {older['weeks']} weeks from"
            f" {older['from_date']}, {newer['code']} covers"
            f" {newer['weeks']} weeks from {newer['from_date']}"
        )

    def keyed(view: dict[str, Any]) -> dict[tuple[str, int, str], dict[str, Any]]:
        return {
            (
                str(line["asset_kind"]),
                int(line["asset_id"]),
                str(line["week_start"]),
            ): line
            for line in view["lines"]
        }

    old_lines, new_lines = keyed(older), keyed(newer)
    changes = []
    for key in sorted(old_lines.keys() & new_lines.keys()):
        before, after = old_lines[key], new_lines[key]
        if before["verdict"] == after["verdict"]:
            continue
        changes.append(
            {
                "asset_kind": key[0],
                "asset_number": after["asset_number"],
                "week_start": key[2],
                "from": before["verdict"],
                "to": after["verdict"],
                "direction": (
                    "improved"
                    if _SEVERITY_RANK[str(after["verdict"])]
                    < _SEVERITY_RANK[str(before["verdict"])]
                    else "worsened"
                ),
                "reasons": after["reasons"],
            }
        )
    old_assets = {(kind, asset_id) for kind, asset_id, _ in old_lines}
    new_assets = {(kind, asset_id) for kind, asset_id, _ in new_lines}
    return {
        "older": older["code"],
        "newer": newer["code"],
        "from_date": older["from_date"],
        "weeks": older["weeks"],
        "changes": changes,
        "improved": sum(1 for c in changes if c["direction"] == "improved"),
        "worsened": sum(1 for c in changes if c["direction"] == "worsened"),
        "assets_joined": sorted(
            {
                str(line["asset_number"])
                for line in newer["lines"]
                if (line["asset_kind"], line["asset_id"]) in new_assets - old_assets
            }
        ),
        "assets_left": sorted(
            {
                str(line["asset_number"])
                for line in older["lines"]
                if (line["asset_kind"], line["asset_id"]) in old_assets - new_assets
            }
        ),
        "short_weeks_before": older["short_weeks"],
        "short_weeks_after": newer["short_weeks"],
    }


def fleetcast_report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """The published forecast covering ``on``, and what is short."""
    on = on or date.today()
    covering = [
        view
        for view in list_forecasts(store, status="published")
        if str(view["from_date"]) <= on.isoformat() <= str(view["to_date"])
    ]
    if not covering:
        raise NotFoundError(
            f"no published fleet forecast covers {on.isoformat()};"
            " create and publish one before the board asks"
        )
    current = covering[-1]
    week = next(
        (
            entry
            for entry in current["summary"]
            if str(entry["week_start"]) <= on.isoformat()
        ),
        current["summary"][0],
    )
    # The summary is chronological; the current week is the last one
    # that has started.
    started = [
        entry
        for entry in current["summary"]
        if str(entry["week_start"]) <= on.isoformat()
    ]
    if started:
        week = started[-1]
    return {
        "on": on.isoformat(),
        "forecast": current["code"],
        "from_date": current["from_date"],
        "to_date": current["to_date"],
        "current_week": week,
        "short_weeks": current["short_weeks"],
        "short_week_count": len(current["short_weeks"]),
    }
