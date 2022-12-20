"""Fitness-to-run exams: the daily examination before work.

Papers say a locomotive may run in principle; the FTR exam says it
may run today.  A fitter walks the checklist for the asset kind --
boiler water and safety valves on steam, oil and coolant on diesel,
brakes, doors and lights on a carriage -- and signs each item
``ok``, ``attention`` or ``fail``, with a note wherever the answer
is not plain ``ok``.  The result is derived, never chosen: any
``fail`` fails the exam and raises a defect on the asset at once
(safety severity where the failed item is a safety item, which also
moves operational stock to maintenance through the defect rules);
``attention`` items pass conditionally and are listed for the shed
book; a clean sheet passes outright.

A daily exam covers its own day; a weekly exam covers seven days
from its date.  ``ftr check`` answers whether an asset is covered
on a date and, when it is not, exactly why: no exam, an expired
exam, or a failed exam with no later pass.  ``ftr due`` is the
morning list of operational stock with no cover for the day.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .billing import next_code
from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .maintenance import report_defect
from .mutations import require_actor
from .stock import get_locomotive, get_vehicle
from .store import Store, lookup_code_or_id, now_iso
from .values import format_time, require_int_range

EXAM_TYPES = ("daily", "weekly")
ITEM_RESULTS = ("ok", "attention", "fail")
VALID_DAYS = {"daily": 0, "weekly": 6}

# Checklist per asset kind; the second tuple names the safety items,
# whose failure raises a safety defect rather than a major one.
CHECKLISTS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "steam": (
        (
            "boiler_water",
            "safety_valves",
            "pressure_gauge",
            "brakes",
            "motion",
            "lubrication",
            "injectors",
            "lamps",
            "whistle",
            "sanders",
        ),
        ("boiler_water", "safety_valves", "brakes"),
    ),
    "diesel": (
        (
            "engine_oil",
            "coolant",
            "fuel_level",
            "brakes",
            "transmission",
            "batteries",
            "lamps",
            "horn",
            "sanders",
        ),
        ("brakes",),
    ),
    "carriage": (
        (
            "brakes",
            "doors",
            "lights",
            "heating",
            "coupling",
            "interior",
            "toilet",
            "emergency_equipment",
        ),
        ("brakes", "doors"),
    ),
    "brake_van": (
        ("brakes", "handbrake", "lamps", "coupling", "stove", "interior"),
        ("brakes", "handbrake"),
    ),
    "wagon": (
        ("brakes", "coupling", "body", "load_security", "handbrake"),
        ("brakes", "coupling"),
    ),
    "van": (
        ("brakes", "doors", "coupling", "body", "handbrake"),
        ("brakes", "coupling"),
    ),
}


def checklist_for(kind: str) -> tuple[str, ...]:
    return CHECKLISTS[kind][0]


def _asset(
    store: Store, locomotive_ref: str | int | None, vehicle_ref: str | int | None
) -> tuple[str, dict[str, Any], str]:
    if (locomotive_ref is None) == (vehicle_ref is None):
        raise ValidationError("name exactly one of a locomotive or a vehicle")
    if locomotive_ref is not None:
        asset = get_locomotive(store, locomotive_ref)
        return "locomotive", asset, str(asset["kind"])
    asset = get_vehicle(store, vehicle_ref)  # type: ignore[arg-type]
    return "vehicle", asset, str(asset["kind"])


def get_exam(store: Store, ref: str | int) -> dict[str, Any]:
    row = lookup_code_or_id(
        store, "ftr_exams", "code", ref, normalize=lambda v: v.strip().upper()
    )
    if row is None:
        raise NotFoundError(f"no such ftr exam: {ref!r}")
    return row


def _view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    if row["locomotive_id"] is not None:
        asset = get_locomotive(store, int(row["locomotive_id"]))
        kind = "locomotive"
    else:
        asset = get_vehicle(store, int(row["vehicle_id"]))
        kind = "vehicle"
    examiner = get_person(store, int(row["examiner_id"]))
    items = store.all(
        "SELECT item, result, note FROM ftr_items WHERE exam_id = ? ORDER BY id",
        (row["id"],),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "asset_kind": kind,
        "asset": asset["number"],
        "asset_type": asset["kind"],
        "examiner": examiner["code"],
        "exam_date": row["exam_date"],
        "exam_time": format_time(int(row["exam_min"])),
        "exam_type": row["exam_type"],
        "result": row["result"],
        "valid_until": row["valid_until"],
        "defect_id": row["defect_id"],
        "attention_items": [i["item"] for i in items if i["result"] == "attention"],
        "failed_items": [i["item"] for i in items if i["result"] == "fail"],
        "items": [
            {"item": i["item"], "result": i["result"], "note": i["note"] or None}
            for i in items
        ],
        "notes": row["notes"] or None,
    }


def _require_fitter(store: Store, person: dict[str, Any], on: date) -> None:
    if person["status"] != "active":
        raise ConflictError(
            f"{person['name']} is {person['status']}; FTR exams are"
            " signed by active fitters"
        )
    row = store.one(
        "SELECT expires_on FROM competencies WHERE person_id = ? AND role = 'fitter'",
        (person["id"],),
    )
    if row is None or str(row["expires_on"]) < on.isoformat():
        raise ConflictError(
            f"{person['name']} holds no fitter competency in date"
            f" on {on.isoformat()}"
        )


def record_exam(
    store: Store,
    actor: str | None,
    *,
    examiner_ref: str | int,
    items: dict[str, str],
    item_notes: dict[str, str] | None = None,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    exam_type: str = "daily",
    exam_min: int = 6 * 60,
    on: date | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    if exam_type not in EXAM_TYPES:
        raise ValidationError(f"exam_type must be one of {', '.join(EXAM_TYPES)}")
    require_int_range(exam_min, what="exam_min", low=0, high=1439)
    on = on or date.today()
    item_notes = item_notes or {}
    with store.write():
        kind, asset, asset_type = _asset(store, locomotive_ref, vehicle_ref)
        if asset["status"] == "withdrawn":
            raise ConflictError(
                f"{kind} {asset['number']} is withdrawn; there is"
                " nothing to examine for traffic"
            )
        checklist, safety_items = CHECKLISTS[asset_type]
        unknown = sorted(set(items) - set(checklist))
        if unknown:
            raise ValidationError(
                f"items not on the {asset_type} checklist: {', '.join(unknown)}"
            )
        missing = [item for item in checklist if item not in items]
        if missing:
            raise ValidationError(
                "the checklist is walked whole; missing: " + ", ".join(missing)
            )
        for item, result in items.items():
            if result not in ITEM_RESULTS:
                raise ValidationError(
                    f"item {item} result must be one of {', '.join(ITEM_RESULTS)}"
                )
            if result != "ok" and not item_notes.get(item, "").strip():
                raise ValidationError(
                    f"item {item} is {result}; the shed book wants a note saying why"
                )
        examiner = get_person(store, examiner_ref)
        _require_fitter(store, examiner, on)
        failed = [item for item in checklist if items[item] == "fail"]
        attention = [item for item in checklist if items[item] == "attention"]
        result = "fail" if failed else "conditional" if attention else "pass"
        valid_until = on + timedelta(days=VALID_DAYS[exam_type])
        code = next_code(store, "ftr_exams", "FTR")
        defect_id = None
        if failed:
            severity = (
                "safety" if any(item in safety_items for item in failed) else "major"
            )
            defect = report_defect(
                store,
                actor,
                title=(
                    f"FTR {code} failed on {', '.join(failed)}"
                    f" ({asset['number']}, {on.isoformat()})"
                ),
                severity=severity,
                locomotive=int(asset["id"]) if kind == "locomotive" else None,
                vehicle=int(asset["id"]) if kind == "vehicle" else None,
                reported_on=on,
            )
            defect_id = int(defect["id"])
        exam_id = store.execute(
            "INSERT INTO ftr_exams (code, locomotive_id, vehicle_id,"
            " examiner_id, exam_date, exam_min, exam_type, result,"
            " valid_until, defect_id, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                int(asset["id"]) if kind == "locomotive" else None,
                int(asset["id"]) if kind == "vehicle" else None,
                examiner["id"],
                on.isoformat(),
                exam_min,
                exam_type,
                result,
                valid_until.isoformat(),
                defect_id,
                notes.strip(),
                now_iso(),
            ),
        )
        for item in checklist:
            store.execute(
                "INSERT INTO ftr_items (exam_id, item, result, note)"
                " VALUES (?, ?, ?, ?)",
                (exam_id, item, items[item], item_notes.get(item, "").strip()),
            )
        store.audit(
            actor,
            "ftr.exam",
            "ftr_exam",
            exam_id,
            {
                "code": code,
                "asset": asset["number"],
                "result": result,
                "failed": failed,
                "attention": attention,
            },
        )
        return _view(store, get_exam(store, exam_id))


def _latest_exam(
    store: Store, kind: str, asset_id: int, on: date
) -> dict[str, Any] | None:
    column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
    return store.one(
        f"SELECT * FROM ftr_exams WHERE {column} = ? AND exam_date <= ?"  # noqa: S608
        " ORDER BY exam_date DESC, exam_min DESC, id DESC",
        (asset_id, on.isoformat()),
    )


def ftr_problems(
    store: Store, kind: str, asset: dict[str, Any], on: date
) -> list[str]:
    """Every reason this asset has no FTR cover on ``on``."""
    exam = _latest_exam(store, kind, int(asset["id"]), on)
    if exam is None:
        return [f"{asset['number']} has no FTR exam on the book"]
    if exam["result"] == "fail":
        return [
            f"latest FTR exam {exam['code']} on {exam['exam_date']}"
            f" failed (defect #{exam['defect_id']}); no later pass"
        ]
    if str(exam["valid_until"]) < on.isoformat():
        return [
            f"FTR cover from {exam['code']} expired {exam['valid_until']};"
            f" a fresh {exam['exam_type']} exam is due"
        ]
    return []


def check_ftr(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    on = on or date.today()
    kind, asset, asset_type = _asset(store, locomotive_ref, vehicle_ref)
    problems = ftr_problems(store, kind, asset, on)
    exam = _latest_exam(store, kind, int(asset["id"]), on)
    return {
        "asset_kind": kind,
        "asset": asset["number"],
        "asset_type": asset_type,
        "on": on.isoformat(),
        "covered": not problems,
        "problems": problems,
        "latest_exam": _view(store, exam) if exam is not None else None,
    }


def ftr_due(store: Store, *, on: date | None = None) -> list[dict[str, Any]]:
    """Operational stock with no FTR cover for the day."""
    on = on or date.today()
    due: list[dict[str, Any]] = []
    for kind, table in (("locomotive", "locomotives"), ("vehicle", "vehicles")):
        for asset in store.all(
            f"SELECT * FROM {table} WHERE status = 'operational' ORDER BY number"  # noqa: S608
        ):
            problems = ftr_problems(store, kind, asset, on)
            if problems:
                due.append(
                    {
                        "asset_kind": kind,
                        "asset": asset["number"],
                        "asset_type": asset["kind"],
                        "problems": problems,
                    }
                )
    return due


def list_exams(
    store: Store,
    *,
    locomotive_ref: str | int | None = None,
    vehicle_ref: str | int | None = None,
    on: date | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    if result is not None and result not in ("pass", "conditional", "fail"):
        raise ValidationError("result must be pass, conditional or fail")
    rows = store.all("SELECT * FROM ftr_exams ORDER BY exam_date, exam_min, id")
    if locomotive_ref is not None or vehicle_ref is not None:
        kind, asset, _ = _asset(store, locomotive_ref, vehicle_ref)
        column = "locomotive_id" if kind == "locomotive" else "vehicle_id"
        rows = [r for r in rows if r[column] == int(asset["id"])]
    if on is not None:
        rows = [r for r in rows if r["exam_date"] == on.isoformat()]
    if result is not None:
        rows = [r for r in rows if r["result"] == result]
    return [_view(store, r) for r in rows]


def ftr_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    rows = store.all(
        "SELECT * FROM ftr_exams WHERE exam_date BETWEEN ? AND ? ORDER BY id",
        (from_date.isoformat(), to_date.isoformat()),
    )
    by_result = {"pass": 0, "conditional": 0, "fail": 0}
    failed_items: dict[str, int] = {}
    attention_items: dict[str, int] = {}
    for row in rows:
        by_result[str(row["result"])] += 1
        for item in store.all(
            "SELECT item, result FROM ftr_items WHERE exam_id = ?", (row["id"],)
        ):
            if item["result"] == "fail":
                failed_items[item["item"]] = failed_items.get(item["item"], 0) + 1
            elif item["result"] == "attention":
                attention_items[item["item"]] = (
                    attention_items.get(item["item"], 0) + 1
                )
    total = len(rows)
    return {
        "from": from_date.isoformat(),
        "to": to_date.isoformat(),
        "exams": total,
        "pass": by_result["pass"],
        "conditional": by_result["conditional"],
        "fail": by_result["fail"],
        "pass_rate_percent": (
            round(100 * (by_result["pass"] + by_result["conditional"]) / total, 1)
            if total
            else None
        ),
        "failed_items": dict(sorted(failed_items.items(), key=lambda kv: -kv[1])),
        "attention_items": dict(
            sorted(attention_items.items(), key=lambda kv: -kv[1])
        ),
    }
