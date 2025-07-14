"""Heritage engineering apprenticeships, funding and assessment.

The workshops train their own: a *programme* is a standard (heritage
engineering technician, carriage restoration, permanent way and so
on) with a level, a planned duration, a funding-band cap, an
off-the-job training percentage, a progress-review interval, the
workshop areas a trainee must rotate through, the English and maths
levels gateway demands, and the share of funding withheld until
completion.  An *apprentice* is a crew person on one programme with
one mentor (who may carry at most four live apprentices), an
employer co-investing a percentage of the funding, and a contracted
week against which off-the-job hours are measured.  Recognised prior
learning shortens the planned duration and shrinks the funding cap in
proportion, never below the twelve-month minimum, and only with a
justification on record.

The apprentice runs ``applied -> on_programme`` and then through
``break_in_learning`` (and back), ``gateway``,
``end_point_assessment`` and ``completed`` or ``failed``; withdrawal
is possible from any live state and stops funding at once.  Planned
end is always derived -- start plus effective duration, less a day,
plus every day spent on a break -- never stored, so a break visibly
pushes the end date out.  *Rotations* through the boiler shop,
machine shop, carriage and wagon, permanent way, signalling,
electrical and fabrication areas may not overlap each other or a
break, must sit inside the planned dates, and are signed off by
their supervisor (by name or person code) once they have run their
course; nobody supervises or signs off themselves.

Off-the-job hours are logged monthly against contracted hours; the
percentage and the shortfall against the programme requirement are
derived from the totals, exactly, with no float in the comparison.
Progress *reviews* fall due every programme interval from the start
or the last review, so overdue is derived too.  *Funding* is its own
ledger: the completion share is withheld, the rest spreads over the
effective duration in monthly instalments that sum to the cent
(remainder cents ride on the earliest months), each claim splits
between employer co-investment and levy, a month partly spent on a
break is pro-rated by its active days, a month wholly on a break
claims nothing, and no claim may push the total past the cap.
Claims are paid against a reference or reversed with a reason,
which frees the month to be claimed again.

*Gateway* is a gate, not a formality: minimum duration served, the
planned end in sight, every required area signed off and no rotation
left unsigned, off-the-job percentage met, a current review at
ninety percent progress or better and not off track, English and
maths at the required levels, and a mentor in place.  The
end-point assessment is booked with an independent assessor --
never the mentor, a rotation supervisor, a reviewer or the
apprentice -- and graded pass, merit, distinction or fail.  A fail
returns the apprentice to gateway for a resit at least four weeks
later, up to the programme's attempt limit, after which the
apprenticeship is failed.  A pass completes it, issues the
certificate reference and only then releases the withheld
completion funding.
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import (
    ConflictError,
    NotFoundError,
    TransitionError,
    ValidationError,
    conflict_or_validation,
)
from .lookups import child_rows, person_code
from .mutations import check_transition, require_actor
from .store import Store, next_code, now_iso, parse_stored_date
from .store import get_record as _get
from .values import format_money, require_choice, require_int_range, require_text

Ref = str | int

AREAS = (
    "boiler_shop",
    "machine_shop",
    "carriage_wagon",
    "permanent_way",
    "signalling",
    "electrical",
    "fabrication",
)
DEFAULT_REQUIRED_AREAS = ("boiler_shop", "machine_shop", "carriage_wagon")
RAG_STATUSES = ("on_track", "at_risk", "off_track")
EPA_GRADES = ("pass", "merit", "distinction", "fail")
PASS_GRADES = ("pass", "merit", "distinction")
PROGRAMME_STATUSES: dict[str, tuple[str, ...]] = {
    "active": ("retired",),
    "retired": (),
}
APPRENTICE_STATUSES: dict[str, tuple[str, ...]] = {
    "applied": ("on_programme", "withdrawn"),
    "on_programme": ("break_in_learning", "gateway", "withdrawn"),
    "break_in_learning": ("on_programme", "withdrawn"),
    "gateway": ("end_point_assessment", "withdrawn"),
    "end_point_assessment": ("completed", "failed", "gateway", "withdrawn"),
    "completed": (),
    "withdrawn": (),
    "failed": (),
}
LIVE_STATUSES = (
    "applied",
    "on_programme",
    "break_in_learning",
    "gateway",
    "end_point_assessment",
)
TERMINAL_STATUSES = ("completed", "withdrawn", "failed")
MIN_DURATION_MONTHS = 12
MENTOR_CAPACITY = 4
GATEWAY_WINDOW_MONTHS = 3
GATEWAY_MIN_PROGRESS = 90
RESIT_GAP_DAYS = 28
REVIEW_DUE_SOON_DAYS = 14


def add_months(day: date, months: int) -> date:
    """Same day ``months`` later, clamped to the month's last day."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    last = calendar.monthrange(year, month)[1]
    return date(year, month, min(day.day, last))


def planned_end(start: date, duration_months: int, break_days: int = 0) -> date:
    """Derived planned end: start plus duration, less a day, plus breaks."""
    require_int_range(duration_months, what="duration months", low=1, high=120)
    require_int_range(break_days, what="break days", low=0, high=3650)
    return add_months(start, duration_months) - timedelta(days=1 - break_days)


def effective_terms(
    duration_months: int, funding_cap_cents: int, prior_learning_months: int
) -> tuple[int, int]:
    """(effective duration, effective cap) after prior learning.

    The cap shrinks in the same proportion as the duration, floored
    to the cent, and the effective duration may not fall below the
    twelve-month minimum however much prior learning is claimed.
    """
    require_int_range(duration_months, what="duration months", low=12, high=60)
    require_int_range(
        funding_cap_cents, what="funding cap cents", low=1, high=1_000_000_000
    )
    require_int_range(
        prior_learning_months, what="prior learning months", low=0, high=48
    )
    effective = duration_months - prior_learning_months
    if effective < MIN_DURATION_MONTHS:
        raise ValidationError(
            f"prior learning of {prior_learning_months} month(s) would leave"
            f" {effective} month(s), under the {MIN_DURATION_MONTHS}-month"
            " minimum duration"
        )
    cap = funding_cap_cents * effective // duration_months
    return effective, cap


def funding_split(
    funding_cap_cents: int, duration_months: int, completion_percent: int
) -> dict[str, Any]:
    """Withheld completion share and monthly instalments, to the cent.

    The completion share is the programme percentage of the cap,
    rounded half up; the remainder spreads over the duration with
    remainder cents on the earliest months, so the instalments plus
    the completion share always sum exactly to the cap.
    """
    require_int_range(
        funding_cap_cents, what="funding cap cents", low=1, high=1_000_000_000
    )
    require_int_range(duration_months, what="duration months", low=1, high=60)
    require_int_range(completion_percent, what="completion percent", low=0, high=100)
    completion = (funding_cap_cents * completion_percent + 50) // 100
    pool = funding_cap_cents - completion
    base, remainder = divmod(pool, duration_months)
    instalments = [
        base + (1 if index < remainder else 0) for index in range(duration_months)
    ]
    return {
        "funding_cap_cents": funding_cap_cents,
        "completion_cents": completion,
        "on_programme_cents": pool,
        "instalments_cents": instalments,
    }


def monthly_instalment(
    funding_cap_cents: int,
    duration_months: int,
    completion_percent: int,
    index: int,
) -> int:
    """The derived instalment for zero-based month ``index``."""
    split = funding_split(funding_cap_cents, duration_months, completion_percent)
    instalments: list[int] = split["instalments_cents"]
    if not 0 <= index < len(instalments):
        raise ValidationError(
            f"instalment index {index} is outside the {duration_months}-month"
            " funding schedule"
        )
    return instalments[index]


def co_investment_split(amount_cents: int, employer_percent: int) -> tuple[int, int]:
    """(employer, levy) shares of a claim; the levy takes the remainder."""
    require_int_range(amount_cents, what="amount cents", low=0, high=1_000_000_000)
    require_int_range(employer_percent, what="co-investment percent", low=0, high=100)
    employer = amount_cents * employer_percent // 100
    return employer, amount_cents - employer


def otj_percent_x100(otj_hundredths: int, contracted_hundredths: int) -> int | None:
    """Off-the-job percentage times 100, rounded half up, or None."""
    if contracted_hundredths <= 0:
        return None
    return (otj_hundredths * 10000 + contracted_hundredths // 2) // (
        contracted_hundredths
    )


def rules() -> dict[str, Any]:
    """The standing apprenticeship rules, for display."""
    return {
        "areas": list(AREAS),
        "default_required_areas": list(DEFAULT_REQUIRED_AREAS),
        "rag_statuses": list(RAG_STATUSES),
        "epa_grades": list(EPA_GRADES),
        "min_duration_months": MIN_DURATION_MONTHS,
        "mentor_capacity": MENTOR_CAPACITY,
        "gateway_window_months": GATEWAY_WINDOW_MONTHS,
        "gateway_min_progress_percent": GATEWAY_MIN_PROGRESS,
        "resit_gap_days": RESIT_GAP_DAYS,
        "statuses": {k: list(v) for k, v in APPRENTICE_STATUSES.items()},
    }


def get_programme(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "apprentices_programmes", ref, "apprenticeship programme")


def get_apprentice(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "apprentices_apprentices", ref, "apprentice")


def get_rotation(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "apprentices_rotations", ref, "rotation")


def get_funding_claim(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "apprentices_funding", ref, "funding claim")


def get_assessment(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "apprentices_assessments", ref, "end-point assessment")


def _require_active_person(store: Store, ref: Ref, *, what: str) -> dict[str, Any]:
    person = get_person(store, ref)
    if person["status"] != "active":
        raise ConflictError(
            f"{what} {person['code']} is {person['status']}, not active"
        )
    return person


def _required_areas(row: dict[str, Any]) -> list[str]:
    return [area for area in str(row["required_areas"]).split(",") if area]


def _breaks(store: Store, apprentice_id: int) -> list[dict[str, Any]]:
    return child_rows(
        store, "apprentices_breaks", "apprentice_id", apprentice_id, "started_on, id"
    )


def _terminal_on(row: dict[str, Any]) -> date | None:
    for column in ("completed_on", "withdrawn_on", "failed_on"):
        if row[column]:
            return parse_stored_date(row[column])
    return None


def _break_days(breaks: list[dict[str, Any]], on: date) -> int:
    total = 0
    for item in breaks:
        started = parse_stored_date(item["started_on"])
        ended = parse_stored_date(item["returned_on"]) if item["returned_on"] else on
        total += max(0, (min(ended, on) - started).days)
    return total


def _start_on(row: dict[str, Any]) -> date:
    return parse_stored_date(row["actual_start_on"] or row["planned_start_on"])


def _derived_end(store: Store, row: dict[str, Any], on: date) -> tuple[date, int]:
    """(planned end, break days) as derived on ``on``.

    For a terminal apprentice the derivation freezes at the
    terminal date, so a withdrawn apprentice's planned end does not
    keep drifting with the calendar.
    """
    terminal = _terminal_on(row)
    effective_on = min(on, terminal) if terminal else on
    days = _break_days(_breaks(store, int(row["id"])), effective_on)
    end = planned_end(_start_on(row), int(row["effective_duration_months"]), days)
    return end, days


def _otj_summary(
    store: Store, row: dict[str, Any], programme: dict[str, Any]
) -> dict[str, Any]:
    logs = child_rows(
        store, "apprentices_otj", "apprentice_id", int(row["id"]), "period_start, id"
    )
    contracted = sum(int(item["contracted_hundredths"]) for item in logs)
    otj = sum(int(item["otj_hundredths"]) for item in logs)
    required_percent = int(programme["otj_percent"])
    # Exact comparison, no floats: otj/contracted >= percent/100.
    met = contracted > 0 and otj * 100 >= contracted * required_percent
    required_hundredths = -(-contracted * required_percent // 100)
    shortfall = max(0, required_hundredths - otj)
    percent_x100 = otj_percent_x100(otj, contracted)
    return {
        "months_logged": len(logs),
        "contracted_hours_hundredths": contracted,
        "contracted_hours": contracted / 100,
        "otj_hours_hundredths": otj,
        "otj_hours": otj / 100,
        "otj_percent": (percent_x100 / 100) if percent_x100 is not None else None,
        "required_percent": required_percent,
        "required_otj_hours_hundredths": required_hundredths,
        "shortfall_hours_hundredths": shortfall,
        "shortfall_hours": shortfall / 100,
        "requirement_met": met,
    }


def _funding_summary(
    store: Store, row: dict[str, Any], programme: dict[str, Any]
) -> dict[str, Any]:
    split = funding_split(
        int(row["funding_cap_cents"]),
        int(row["effective_duration_months"]),
        int(programme["completion_percent"]),
    )
    claims = [
        item
        for item in child_rows(
            store,
            "apprentices_funding",
            "apprentice_id",
            int(row["id"]),
            "claimed_on, id",
        )
        if item["status"] != "reversed"
    ]
    monthly = sum(
        int(item["amount_cents"]) for item in claims if item["kind"] == "monthly"
    )
    completion = sum(
        int(item["amount_cents"]) for item in claims if item["kind"] == "completion"
    )
    paid = sum(int(item["amount_cents"]) for item in claims if item["status"] == "paid")
    employer = sum(int(item["employer_cents"]) for item in claims)
    levy = sum(int(item["levy_cents"]) for item in claims)
    claimed = monthly + completion
    return {
        "funding_cap_cents": int(row["funding_cap_cents"]),
        "funding_cap": format_money(int(row["funding_cap_cents"])),
        "on_programme_cents": split["on_programme_cents"],
        "completion_withheld_cents": split["completion_cents"],
        "completion_withheld": format_money(int(split["completion_cents"])),
        "monthly_claimed_cents": monthly,
        "monthly_claimed": format_money(monthly),
        "completion_claimed_cents": completion,
        "claimed_cents": claimed,
        "claimed": format_money(claimed),
        "paid_cents": paid,
        "paid": format_money(paid),
        "unpaid_cents": claimed - paid,
        "employer_cents": employer,
        "employer": format_money(employer),
        "levy_cents": levy,
        "levy": format_money(levy),
        "headroom_cents": int(row["funding_cap_cents"]) - claimed,
        "headroom": format_money(int(row["funding_cap_cents"]) - claimed),
        "claims": len(claims),
    }


def _reviews(store: Store, apprentice_id: int) -> list[dict[str, Any]]:
    return child_rows(
        store, "apprentices_reviews", "apprentice_id", apprentice_id, "reviewed_on, id"
    )


def _review_due(
    store: Store, row: dict[str, Any], programme: dict[str, Any]
) -> date | None:
    """Next review due date, derived from start or the last review."""
    if row["status"] not in ("on_programme", "break_in_learning"):
        return None
    reviews = _reviews(store, int(row["id"]))
    base = parse_stored_date(reviews[-1]["reviewed_on"]) if reviews else _start_on(row)
    return base + timedelta(weeks=int(programme["review_interval_weeks"]))


def _programme_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    apprentices = store.all(
        "SELECT status FROM apprentices_apprentices WHERE programme_id = ?",
        (row["id"],),
    )
    split = funding_split(
        int(row["funding_cap_cents"]),
        int(row["duration_months"]),
        int(row["completion_percent"]),
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "standard_ref": row["standard_ref"],
        "level": row["level"],
        "duration_months": row["duration_months"],
        "funding_cap_cents": row["funding_cap_cents"],
        "funding_cap": format_money(int(row["funding_cap_cents"])),
        "otj_percent": row["otj_percent"],
        "review_interval_weeks": row["review_interval_weeks"],
        "completion_percent": row["completion_percent"],
        "completion_withheld_cents": split["completion_cents"],
        "required_areas": _required_areas(row),
        "english_level": row["english_level"],
        "maths_level": row["maths_level"],
        "max_epa_attempts": row["max_epa_attempts"],
        "status": row["status"],
        "retired_on": row["retired_on"],
        "retire_reason": row["retire_reason"],
        "apprentices": len(apprentices),
        "live_apprentices": sum(
            1 for item in apprentices if item["status"] in LIVE_STATUSES
        ),
        "completed_apprentices": sum(
            1 for item in apprentices if item["status"] == "completed"
        ),
        "notes": row["notes"],
    }


def _break_view(row: dict[str, Any], on: date) -> dict[str, Any]:
    started = parse_stored_date(row["started_on"])
    ended = parse_stored_date(row["returned_on"]) if row["returned_on"] else on
    return {
        "id": row["id"],
        "code": row["code"],
        "started_on": row["started_on"],
        "expected_return_on": row["expected_return_on"],
        "returned_on": row["returned_on"],
        "open": row["returned_on"] is None,
        "days": max(0, (ended - started).days),
        "return_overdue": bool(
            row["returned_on"] is None
            and parse_stored_date(row["expected_return_on"]) < on
        ),
        "reason": row["reason"],
        "return_notes": row["return_notes"],
    }


def _rotation_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    apprentice = get_apprentice(store, int(row["apprentice_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "apprentice": apprentice["code"],
        "area": row["area"],
        "supervisor": person_code(store, row["supervisor_person_id"]),
        "starts_on": row["starts_on"],
        "ends_on": row["ends_on"],
        "days": (
            parse_stored_date(row["ends_on"]) - parse_stored_date(row["starts_on"])
        ).days
        + 1,
        "objectives": row["objectives"],
        "status": row["status"],
        "signed_off_on": row["signed_off_on"],
        "signed_off_by": row["signed_off_by"],
        "signoff_notes": row["signoff_notes"],
        "cancel_reason": row["cancel_reason"],
    }


def _review_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    apprentice = get_apprentice(store, int(row["apprentice_id"]))
    programme = get_programme(store, int(apprentice["programme_id"]))
    reviewed = parse_stored_date(row["reviewed_on"])
    earlier = [
        item
        for item in _reviews(store, int(row["apprentice_id"]))
        if parse_stored_date(item["reviewed_on"]) < reviewed
    ]
    previous = int(earlier[-1]["progress_percent"]) if earlier else None
    progress = int(row["progress_percent"])
    return {
        "id": row["id"],
        "code": row["code"],
        "apprentice": apprentice["code"],
        "reviewer": person_code(store, row["reviewer_person_id"]),
        "reviewed_on": row["reviewed_on"],
        "progress_percent": progress,
        "previous_progress_percent": previous,
        "progress_regressed": bool(previous is not None and progress < previous),
        "rag": row["rag"],
        "targets": row["targets"],
        "next_due_on": (
            reviewed + timedelta(weeks=int(programme["review_interval_weeks"]))
        ).isoformat(),
        "notes": row["notes"],
    }


def _otj_view(row: dict[str, Any]) -> dict[str, Any]:
    contracted = int(row["contracted_hundredths"])
    otj = int(row["otj_hundredths"])
    percent_x100 = otj_percent_x100(otj, contracted)
    return {
        "id": row["id"],
        "code": row["code"],
        "period_start": row["period_start"],
        "contracted_hours_hundredths": contracted,
        "contracted_hours": contracted / 100,
        "otj_hours_hundredths": otj,
        "otj_hours": otj / 100,
        "otj_percent": (percent_x100 / 100) if percent_x100 is not None else None,
        "amended_reason": row["amended_reason"],
        "notes": row["notes"],
    }


def _funding_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    apprentice = get_apprentice(store, int(row["apprentice_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "apprentice": apprentice["code"],
        "kind": row["kind"],
        "period_start": row["period_start"],
        "instalment_index": row["instalment_index"],
        "amount_cents": row["amount_cents"],
        "amount": format_money(int(row["amount_cents"])),
        "employer_cents": row["employer_cents"],
        "employer": format_money(int(row["employer_cents"])),
        "levy_cents": row["levy_cents"],
        "levy": format_money(int(row["levy_cents"])),
        "status": row["status"],
        "claimed_on": row["claimed_on"],
        "paid_on": row["paid_on"],
        "payment_ref": row["payment_ref"],
        "reversed_on": row["reversed_on"],
        "reversal_reason": row["reversal_reason"],
    }


def _assessment_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    apprentice = get_apprentice(store, int(row["apprentice_id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "apprentice": apprentice["code"],
        "attempt_no": row["attempt_no"],
        "assessor_name": row["assessor_name"],
        "assessor_org": row["assessor_org"],
        "booked_on": row["booked_on"],
        "scheduled_on": row["scheduled_on"],
        "status": row["status"],
        "result": row["result"],
        "assessed_on": row["assessed_on"],
        "feedback": row["feedback"],
        "cancel_reason": row["cancel_reason"],
    }


def _gateway_blockers(
    store: Store, row: dict[str, Any], programme: dict[str, Any], on: date
) -> tuple[list[str], list[str]]:
    """(blockers, warnings) for gateway on ``on``; the gate itself."""
    blockers: list[str] = []
    warnings: list[str] = []
    status = str(row["status"])
    if status != "on_programme":
        blockers.append(f"apprentice is {status}, not on_programme")
    if row["mentor_person_id"] is None:
        blockers.append("no mentor assigned")
    end, break_days = _derived_end(store, row, on)
    start = _start_on(row)
    minimum = planned_end(start, MIN_DURATION_MONTHS, break_days)
    if on < minimum:
        blockers.append(
            f"minimum {MIN_DURATION_MONTHS}-month duration not served"
            f" until {minimum.isoformat()}"
        )
    window_opens = add_months(end + timedelta(days=1), -GATEWAY_WINDOW_MONTHS)
    if on < window_opens:
        blockers.append(
            f"gateway window opens {window_opens.isoformat()},"
            f" {GATEWAY_WINDOW_MONTHS} months before the planned end"
            f" {end.isoformat()}"
        )
    if on > end and status == "on_programme":
        warnings.append(f"planned end {end.isoformat()} has passed")
    rotations = child_rows(
        store, "apprentices_rotations", "apprentice_id", int(row["id"]), "starts_on, id"
    )
    signed_areas = {
        str(item["area"]) for item in rotations if item["status"] == "signed_off"
    }
    for area in _required_areas(programme):
        if area not in signed_areas:
            blockers.append(f"required rotation area {area} not signed off")
    unsigned = [item for item in rotations if item["status"] == "planned"]
    for item in unsigned:
        blockers.append(f"rotation {item['code']} ({item['area']}) is not signed off")
    otj = _otj_summary(store, row, programme)
    if not otj["months_logged"]:
        blockers.append("no off-the-job hours logged")
    elif not otj["requirement_met"]:
        blockers.append(
            f"off-the-job training is {otj['otj_percent']}% against"
            f" {otj['required_percent']}% required"
            f" ({otj['shortfall_hours']} hour(s) short)"
        )
    reviews = _reviews(store, int(row["id"]))
    if not reviews:
        blockers.append("no progress review on record")
    else:
        latest = reviews[-1]
        due = parse_stored_date(latest["reviewed_on"]) + timedelta(
            weeks=int(programme["review_interval_weeks"])
        )
        if due < on:
            blockers.append(
                f"progress review overdue since {due.isoformat()}"
                f" (last {latest['reviewed_on']})"
            )
        elif (due - on).days <= REVIEW_DUE_SOON_DAYS:
            warnings.append(f"next progress review due {due.isoformat()}")
        if int(latest["progress_percent"]) < GATEWAY_MIN_PROGRESS:
            blockers.append(
                f"latest review progress is {latest['progress_percent']}%,"
                f" under the {GATEWAY_MIN_PROGRESS}% gateway floor"
            )
        if latest["rag"] == "off_track":
            blockers.append("latest review is off_track")
    for subject in ("english", "maths"):
        required = int(programme[f"{subject}_level"])
        achieved = row[f"{subject}_level"]
        if achieved is None or int(achieved) < required:
            blockers.append(
                f"{subject} level {required} required,"
                f" recorded {achieved if achieved is not None else 'none'}"
            )
    funding = _funding_summary(store, row, programme)
    if int(funding["headroom_cents"]) < 0:  # pragma: no cover - claims refuse it
        blockers.append("funding claimed past the cap")
    return blockers, warnings


def _apprentice_view(
    store: Store, row: dict[str, Any], on: date, *, detail: bool = False
) -> dict[str, Any]:
    programme = get_programme(store, int(row["programme_id"]))
    person = get_person(store, int(row["person_id"]))
    end, break_days = _derived_end(store, row, on)
    start = _start_on(row)
    terminal = _terminal_on(row)
    served_to = min(on, terminal) if terminal else on
    served_days = max(0, (served_to - start).days + 1 - break_days)
    review_due = _review_due(store, row, programme)
    blockers, _warnings = _gateway_blockers(store, row, programme, on)
    view: dict[str, Any] = {
        "id": row["id"],
        "code": row["code"],
        "programme": programme["code"],
        "programme_name": programme["name"],
        "level": programme["level"],
        "person": person["code"],
        "person_name": person["name"],
        "mentor": person_code(store, row["mentor_person_id"]),
        "employer_name": row["employer_name"],
        "status": row["status"],
        "applied_on": row["applied_on"],
        "planned_start_on": row["planned_start_on"],
        "actual_start_on": row["actual_start_on"],
        "planned_end_on": end.isoformat(),
        "effective_duration_months": row["effective_duration_months"],
        "prior_learning_months": row["prior_learning_months"],
        "prior_learning_justification": row["prior_learning_justification"],
        "break_days": break_days,
        "served_days": served_days if row["actual_start_on"] else 0,
        "days_to_planned_end": (end - on).days,
        "overdue_planned_end": bool(
            row["status"] in ("on_programme", "break_in_learning") and end < on
        ),
        "co_investment_percent": row["co_investment_percent"],
        "contracted_hours_per_week": int(row["contracted_hours_hundredths"]) / 100,
        "english_level": row["english_level"],
        "maths_level": row["maths_level"],
        "skills_recorded_on": row["skills_recorded_on"],
        "gateway_on": row["gateway_on"],
        "gateway_ready": not blockers,
        "gateway_blockers": blockers,
        "next_review_due": review_due.isoformat() if review_due else None,
        "review_overdue": bool(review_due and review_due < on),
        "completed_on": row["completed_on"],
        "certificate_ref": row["certificate_ref"],
        "completion_grade": row["completion_grade"],
        "withdrawn_on": row["withdrawn_on"],
        "withdrawal_reason": row["withdrawal_reason"],
        "failed_on": row["failed_on"],
        "otj": _otj_summary(store, row, programme),
        "funding": _funding_summary(store, row, programme),
        "notes": row["notes"],
    }
    if detail:
        view["breaks"] = [
            _break_view(item, on) for item in _breaks(store, int(row["id"]))
        ]
        view["rotations"] = [
            _rotation_view(store, item)
            for item in child_rows(
                store,
                "apprentices_rotations",
                "apprentice_id",
                int(row["id"]),
                "starts_on, id",
            )
        ]
        view["reviews"] = [
            _review_view(store, item) for item in _reviews(store, int(row["id"]))
        ]
        view["otj_logs"] = [
            _otj_view(item)
            for item in child_rows(
                store,
                "apprentices_otj",
                "apprentice_id",
                int(row["id"]),
                "period_start, id",
            )
        ]
        view["funding_claims"] = [
            _funding_view(store, item)
            for item in child_rows(
                store,
                "apprentices_funding",
                "apprentice_id",
                int(row["id"]),
                "claimed_on, id",
            )
        ]
        view["assessments"] = [
            _assessment_view(store, item)
            for item in child_rows(
                store,
                "apprentices_assessments",
                "apprentice_id",
                int(row["id"]),
                "attempt_no, id",
            )
        ]
    return view


def add_programme(
    store: Store,
    actor: str | None,
    *,
    name: str,
    level: int,
    duration_months: int,
    funding_cap_cents: int,
    standard_ref: str = "",
    otj_percent: int = 20,
    review_interval_weeks: int = 12,
    completion_percent: int = 20,
    required_areas: tuple[str, ...] | list[str] | None = None,
    english_level: int = 1,
    maths_level: int = 1,
    max_epa_attempts: int = 3,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Add an apprenticeship programme (a standard the shops train to)."""
    actor = require_actor(actor)
    name = require_text(name, what="programme name", max_len=160)
    require_int_range(level, what="level", low=2, high=5)
    require_int_range(duration_months, what="duration months", low=12, high=60)
    require_int_range(
        funding_cap_cents, what="funding cap cents", low=1, high=1_000_000_000
    )
    require_int_range(otj_percent, what="off-the-job percent", low=5, high=50)
    require_int_range(
        review_interval_weeks, what="review interval weeks", low=4, high=26
    )
    require_int_range(completion_percent, what="completion percent", low=10, high=30)
    require_int_range(english_level, what="english level", low=0, high=2)
    require_int_range(maths_level, what="maths level", low=0, high=2)
    require_int_range(max_epa_attempts, what="max EPA attempts", low=1, high=4)
    areas = list(required_areas) if required_areas else list(DEFAULT_REQUIRED_AREAS)
    for area in areas:
        require_choice(area, AREAS, "required area")
    if len(set(areas)) != len(areas):
        raise ValidationError("required areas must not repeat")
    on = on or date.today()
    with store.write():
        code = next_code(store, "apprentices_programmes", "APPR")
        programme_id = store.execute(
            "INSERT INTO apprentices_programmes (code, name, standard_ref,"
            " level, duration_months, funding_cap_cents, otj_percent,"
            " review_interval_weeks, completion_percent, required_areas,"
            " english_level, maths_level, max_epa_attempts, status, notes,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,"
            " 'active', ?, ?)",
            (
                code,
                name,
                standard_ref.strip()[:80],
                level,
                duration_months,
                funding_cap_cents,
                otj_percent,
                review_interval_weeks,
                completion_percent,
                ",".join(areas),
                english_level,
                maths_level,
                max_epa_attempts,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "apprentice.programme.add",
            "apprentices_programmes",
            programme_id,
            {"code": code, "level": level, "on": on.isoformat()},
        )
        return _programme_view(store, get_programme(store, programme_id))


def retire_programme(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Retire a programme: no new applications, live ones run on."""
    actor = require_actor(actor)
    reason = require_text(reason, what="retire reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_programme(store, ref)
        check_transition("programme", str(row["status"]), "retired", PROGRAMME_STATUSES)
        store.execute(
            "UPDATE apprentices_programmes SET status = 'retired',"
            " retired_on = ?, retire_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "apprentice.programme.retire",
            "apprentices_programmes",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _programme_view(store, get_programme(store, int(row["id"])))


def list_programmes(
    store: Store, *, status: str | None = None, level: int | None = None
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(PROGRAMME_STATUSES), "programme status")
    if level is not None:
        require_int_range(level, what="level", low=2, high=5)
    sql = "SELECT * FROM apprentices_programmes WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if level is not None:
        sql += " AND level = ?"
        params.append(level)
    sql += " ORDER BY code"
    return [_programme_view(store, row) for row in store.all(sql, tuple(params))]


def show_programme(store: Store, ref: Ref) -> dict[str, Any]:
    return _programme_view(store, get_programme(store, ref))


def _check_mentor_capacity(
    store: Store, mentor_id: int, *, excluding_apprentice_id: int | None = None
) -> None:
    rows = store.all(
        "SELECT id, code FROM apprentices_apprentices"
        " WHERE mentor_person_id = ? AND status IN"
        " ('applied', 'on_programme', 'break_in_learning', 'gateway',"
        "  'end_point_assessment') ORDER BY code",
        (mentor_id,),
    )
    live = [row for row in rows if row["id"] != excluding_apprentice_id]
    if len(live) >= MENTOR_CAPACITY:
        codes = ", ".join(str(row["code"]) for row in live)
        raise ConflictError(
            f"mentor already carries {len(live)} live apprentices ({codes});"
            f" the cap is {MENTOR_CAPACITY}"
        )


def apply_apprentice(
    store: Store,
    actor: str | None,
    *,
    programme_ref: Ref,
    person_ref: Ref,
    employer_name: str,
    planned_start_on: date,
    mentor_ref: Ref | None = None,
    prior_learning_months: int = 0,
    prior_learning_justification: str = "",
    co_investment_percent: int = 5,
    contracted_hours_hundredths: int = 3750,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Record an application: a crew person onto an active programme."""
    actor = require_actor(actor)
    employer_name = require_text(employer_name, what="employer name", max_len=160)
    require_int_range(
        co_investment_percent, what="co-investment percent", low=0, high=100
    )
    require_int_range(
        contracted_hours_hundredths,
        what="contracted hours per week",
        low=400,
        high=6000,
    )
    justification = prior_learning_justification.strip()[:500]
    if prior_learning_months > 0 and not justification:
        raise ValidationError(
            "prior learning needs a justification on record"
            " (--prior-learning-justification)"
        )
    on = on or date.today()
    if planned_start_on < on:
        raise ValidationError("planned start cannot precede the application date")
    with store.write():
        programme = get_programme(store, programme_ref)
        if programme["status"] != "active":
            raise ConflictError(
                f"programme {programme['code']} is retired; no new applications"
            )
        person = _require_active_person(store, person_ref, what="apprentice")
        live = store.one(
            "SELECT code, status FROM apprentices_apprentices"
            " WHERE person_id = ? AND status IN"
            " ('applied', 'on_programme', 'break_in_learning', 'gateway',"
            "  'end_point_assessment')",
            (person["id"],),
        )
        if live is not None:
            raise ConflictError(
                f"{person['code']} already has a live apprenticeship"
                f" {live['code']} ({live['status']})"
            )
        mentor_id: int | None = None
        if mentor_ref is not None:
            mentor = _require_active_person(store, mentor_ref, what="mentor")
            if int(mentor["id"]) == int(person["id"]):
                raise ValidationError("an apprentice cannot mentor themselves")
            _check_mentor_capacity(store, int(mentor["id"]))
            mentor_id = int(mentor["id"])
        effective_months, effective_cap = effective_terms(
            int(programme["duration_months"]),
            int(programme["funding_cap_cents"]),
            prior_learning_months,
        )
        code = next_code(store, "apprentices_apprentices", "APPT")
        apprentice_id = store.execute(
            "INSERT INTO apprentices_apprentices (code, programme_id,"
            " person_id, mentor_person_id, employer_name, status,"
            " applied_on, planned_start_on, effective_duration_months,"
            " funding_cap_cents, prior_learning_months,"
            " prior_learning_justification, co_investment_percent,"
            " contracted_hours_hundredths, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'applied', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                programme["id"],
                person["id"],
                mentor_id,
                employer_name,
                on.isoformat(),
                planned_start_on.isoformat(),
                effective_months,
                effective_cap,
                prior_learning_months,
                justification,
                co_investment_percent,
                contracted_hours_hundredths,
                notes.strip()[:300],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "apprentice.apply",
            "apprentices_apprentices",
            apprentice_id,
            {
                "code": code,
                "programme": programme["code"],
                "person": person["code"],
                "effective_duration_months": effective_months,
                "funding_cap_cents": effective_cap,
            },
        )
        return _apprentice_view(store, get_apprentice(store, apprentice_id), on)


def assign_mentor(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    mentor_ref: Ref,
    on: date | None = None,
) -> dict[str, Any]:
    """Assign or change the mentor, inside the live-apprentice cap."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        if row["status"] in TERMINAL_STATUSES:
            raise TransitionError(f"apprentice is {row['status']}; no mentor to assign")
        mentor = _require_active_person(store, mentor_ref, what="mentor")
        if int(mentor["id"]) == int(row["person_id"]):
            raise ValidationError("an apprentice cannot mentor themselves")
        if row["mentor_person_id"] is not None and int(row["mentor_person_id"]) == int(
            mentor["id"]
        ):
            raise ConflictError(f"{mentor['code']} already mentors {row['code']}")
        _check_mentor_capacity(
            store, int(mentor["id"]), excluding_apprentice_id=int(row["id"])
        )
        store.execute(
            "UPDATE apprentices_apprentices SET mentor_person_id = ? WHERE id = ?",
            (mentor["id"], row["id"]),
        )
        store.audit(
            actor,
            "apprentice.mentor.assign",
            "apprentices_apprentices",
            int(row["id"]),
            {"code": row["code"], "mentor": mentor["code"]},
        )
        return _apprentice_view(store, get_apprentice(store, int(row["id"])), on)


def start_apprentice(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Start the apprenticeship; a mentor must already be in place."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        check_transition(
            "apprentice", str(row["status"]), "on_programme", APPRENTICE_STATUSES
        )
        if on < parse_stored_date(row["applied_on"]):
            raise ValidationError("an apprenticeship cannot start before applying")
        if row["mentor_person_id"] is None:
            raise ConflictError(
                f"{row['code']} has no mentor; assign one before starting"
            )
        _require_active_person(store, int(row["person_id"]), what="apprentice")
        _require_active_person(store, int(row["mentor_person_id"]), what="mentor")
        store.execute(
            "UPDATE apprentices_apprentices SET status = 'on_programme',"
            " actual_start_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "apprentice.start",
            "apprentices_apprentices",
            int(row["id"]),
            {"code": row["code"], "started_on": on.isoformat()},
        )
        return _apprentice_view(store, get_apprentice(store, int(row["id"])), on)


def start_break(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    expected_return_on: date,
    on: date | None = None,
) -> dict[str, Any]:
    """Put the apprenticeship on a break in learning.

    Funding pauses and the derived planned end pushes out by the
    break's length; a planned rotation overlapping the expected
    break window must be moved or cancelled first.
    """
    actor = require_actor(actor)
    reason = require_text(reason, what="break reason", max_len=300)
    on = on or date.today()
    if expected_return_on <= on:
        raise ValidationError("expected return must be after the break start")
    with store.write():
        row = get_apprentice(store, ref)
        check_transition(
            "apprentice",
            str(row["status"]),
            "break_in_learning",
            APPRENTICE_STATUSES,
        )
        if on < _start_on(row):
            raise ValidationError("a break cannot start before the apprenticeship")
        clashing = [
            item
            for item in child_rows(
                store,
                "apprentices_rotations",
                "apprentice_id",
                int(row["id"]),
                "starts_on, id",
            )
            if item["status"] == "planned"
            and parse_stored_date(item["starts_on"]) < expected_return_on
            and parse_stored_date(item["ends_on"]) >= on
        ]
        if clashing:
            codes = ", ".join(f"{item['code']} ({item['area']})" for item in clashing)
            raise ConflictError(
                f"planned rotations overlap the break: {codes};"
                " cancel or reschedule them first"
            )
        code = next_code(store, "apprentices_breaks", "APBR")
        break_id = store.execute(
            "INSERT INTO apprentices_breaks (code, apprentice_id, started_on,"
            " expected_return_on, reason, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                code,
                row["id"],
                on.isoformat(),
                expected_return_on.isoformat(),
                reason,
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE apprentices_apprentices"
            " SET status = 'break_in_learning' WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "apprentice.break.start",
            "apprentices_breaks",
            break_id,
            {"code": code, "apprentice": row["code"], "reason": reason},
        )
        return _apprentice_view(store, get_apprentice(store, int(row["id"])), on)


def return_from_break(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Return from a break; the planned end has shifted by its length."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        check_transition(
            "apprentice", str(row["status"]), "on_programme", APPRENTICE_STATUSES
        )
        open_break = store.one(
            "SELECT * FROM apprentices_breaks WHERE apprentice_id = ?"
            " AND returned_on IS NULL",
            (row["id"],),
        )
        if open_break is None:  # pragma: no cover - status implies a break
            raise ConflictError(f"{row['code']} has no open break to return from")
        if on <= parse_stored_date(open_break["started_on"]):
            raise ValidationError("return must be after the break start")
        store.execute(
            "UPDATE apprentices_breaks SET returned_on = ?, return_notes = ?"
            " WHERE id = ?",
            (on.isoformat(), notes.strip()[:300], open_break["id"]),
        )
        store.execute(
            "UPDATE apprentices_apprentices SET status = 'on_programme'"
            " WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "apprentice.break.return",
            "apprentices_breaks",
            int(open_break["id"]),
            {
                "code": open_break["code"],
                "apprentice": row["code"],
                "days": (on - parse_stored_date(open_break["started_on"])).days,
            },
        )
        return _apprentice_view(store, get_apprentice(store, int(row["id"])), on)


def withdraw_apprentice(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Withdraw from any live state; funding stops from that day."""
    actor = require_actor(actor)
    reason = require_text(reason, what="withdrawal reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        check_transition(
            "apprentice", str(row["status"]), "withdrawn", APPRENTICE_STATUSES
        )
        if on < parse_stored_date(row["applied_on"]):
            raise ValidationError("withdrawal cannot precede the application")
        open_break = store.one(
            "SELECT * FROM apprentices_breaks WHERE apprentice_id = ?"
            " AND returned_on IS NULL",
            (row["id"],),
        )
        if open_break is not None and on > parse_stored_date(open_break["started_on"]):
            store.execute(
                "UPDATE apprentices_breaks SET returned_on = ?,"
                " return_notes = 'withdrawn during break' WHERE id = ?",
                (on.isoformat(), open_break["id"]),
            )
        store.execute(
            "UPDATE apprentices_apprentices SET status = 'withdrawn',"
            " withdrawn_on = ?, withdrawal_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "apprentice.withdraw",
            "apprentices_apprentices",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _apprentice_view(store, get_apprentice(store, int(row["id"])), on)


def record_skills(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    english_level: int | None = None,
    maths_level: int | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Record English/maths levels; a recorded level never goes down."""
    actor = require_actor(actor)
    if english_level is None and maths_level is None:
        raise ValidationError("record at least one of english or maths level")
    for what, level in (("english", english_level), ("maths", maths_level)):
        if level is not None:
            require_int_range(level, what=f"{what} level", low=0, high=2)
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        if row["status"] in TERMINAL_STATUSES:
            raise TransitionError(f"apprentice is {row['status']}; skills are closed")
        updates: dict[str, int] = {}
        for subject, level in (
            ("english", english_level),
            ("maths", maths_level),
        ):
            if level is None:
                continue
            current = row[f"{subject}_level"]
            if current is not None and level < int(current):
                raise ConflictError(
                    f"{subject} level {current} is already recorded;"
                    f" it cannot drop to {level}"
                )
            updates[subject] = level
        assignments = ", ".join(f"{subject}_level = ?" for subject in updates)
        store.execute(
            f"UPDATE apprentices_apprentices SET {assignments},"  # noqa: S608
            " skills_recorded_on = ? WHERE id = ?",
            (*updates.values(), on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "apprentice.skills.record",
            "apprentices_apprentices",
            int(row["id"]),
            {"code": row["code"], **updates},
        )
        return _apprentice_view(store, get_apprentice(store, int(row["id"])), on)


def list_apprentices(
    store: Store,
    *,
    status: str | None = None,
    programme_ref: Ref | None = None,
    mentor_ref: Ref | None = None,
    on: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, tuple(APPRENTICE_STATUSES), "apprentice status")
    sql = "SELECT * FROM apprentices_apprentices WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    if programme_ref is not None:
        sql += " AND programme_id = ?"
        params.append(get_programme(store, programme_ref)["id"])
    if mentor_ref is not None:
        sql += " AND mentor_person_id = ?"
        params.append(get_person(store, mentor_ref)["id"])
    sql += " ORDER BY code"
    on = on or date.today()
    return [_apprentice_view(store, row, on) for row in store.all(sql, tuple(params))]


def show_apprentice(
    store: Store, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    return _apprentice_view(
        store, get_apprentice(store, ref), on or date.today(), detail=True
    )


def add_rotation(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    area: str,
    supervisor_ref: Ref,
    starts_on: date,
    ends_on: date,
    objectives: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Plan a workshop rotation inside the apprenticeship dates.

    Rotations may not overlap each other or a break, and the
    supervisor is somebody other than the apprentice.
    """
    actor = require_actor(actor)
    require_choice(area, AREAS, "rotation area")
    if ends_on < starts_on:
        raise ValidationError("rotation end cannot precede its start")
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        if row["status"] not in ("applied", "on_programme", "break_in_learning"):
            raise TransitionError(
                f"apprentice is {row['status']}; rotations are closed"
            )
        supervisor = _require_active_person(store, supervisor_ref, what="supervisor")
        if int(supervisor["id"]) == int(row["person_id"]):
            raise ValidationError("an apprentice cannot supervise themselves")
        start = _start_on(row)
        end, _days = _derived_end(store, row, max(on, ends_on))
        if starts_on < start or ends_on > end:
            raise ConflictError(
                f"rotation {starts_on.isoformat()} to {ends_on.isoformat()}"
                f" sits outside the apprenticeship {start.isoformat()}"
                f" to {end.isoformat()}"
            )
        for item in child_rows(
            store,
            "apprentices_rotations",
            "apprentice_id",
            int(row["id"]),
            "starts_on, id",
        ):
            if item["status"] == "cancelled":
                continue
            if (
                starts_on <= parse_stored_date(item["ends_on"])
                and parse_stored_date(item["starts_on"]) <= ends_on
            ):
                raise ConflictError(
                    f"rotation overlaps {item['code']} ({item['area']}"
                    f" {item['starts_on']} to {item['ends_on']})"
                )
        for item in _breaks(store, int(row["id"])):
            break_end = (
                parse_stored_date(item["returned_on"])
                if item["returned_on"]
                else parse_stored_date(item["expected_return_on"])
            )
            if (
                starts_on < break_end
                and parse_stored_date(item["started_on"]) <= ends_on
            ):
                raise ConflictError(
                    f"rotation overlaps break {item['code']}"
                    f" ({item['started_on']} to {break_end.isoformat()})"
                )
        code = next_code(store, "apprentices_rotations", "APRO")
        rotation_id = store.execute(
            "INSERT INTO apprentices_rotations (code, apprentice_id, area,"
            " supervisor_person_id, starts_on, ends_on, objectives, status,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?)",
            (
                code,
                row["id"],
                area,
                supervisor["id"],
                starts_on.isoformat(),
                ends_on.isoformat(),
                objectives.strip()[:500],
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "apprentice.rotation.add",
            "apprentices_rotations",
            rotation_id,
            {"code": code, "apprentice": row["code"], "area": area},
        )
        return _rotation_view(store, get_rotation(store, rotation_id))


def sign_off_rotation(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Sign a rotation off, by its supervisor once it has run.

    The actor must be the supervisor, by person name or code, so a
    rotation is never signed off by the apprentice or a bystander.
    """
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_rotation(store, ref)
        if row["status"] != "planned":
            raise TransitionError(f"rotation is {row['status']}, not planned")
        apprentice = get_apprentice(store, int(row["apprentice_id"]))
        if apprentice["status"] not in (
            "on_programme",
            "break_in_learning",
            "gateway",
        ):
            raise TransitionError(
                f"apprentice is {apprentice['status']}; sign-off is closed"
            )
        if on < parse_stored_date(row["ends_on"]):
            raise ConflictError(
                f"rotation runs to {row['ends_on']}; sign it off once it"
                " has run its course"
            )
        supervisor = get_person(store, int(row["supervisor_person_id"]))
        if actor.strip().lower() not in (
            str(supervisor["name"]).strip().lower(),
            str(supervisor["code"]).strip().lower(),
        ):
            raise ConflictError(
                f"rotation {row['code']} is signed off by its supervisor"
                f" {supervisor['name']} ({supervisor['code']}), not {actor!r}"
            )
        store.execute(
            "UPDATE apprentices_rotations SET status = 'signed_off',"
            " signed_off_on = ?, signed_off_by = ?, signoff_notes = ?"
            " WHERE id = ?",
            (on.isoformat(), actor, notes.strip()[:500], row["id"]),
        )
        store.audit(
            actor,
            "apprentice.rotation.sign_off",
            "apprentices_rotations",
            int(row["id"]),
            {"code": row["code"], "apprentice": apprentice["code"]},
        )
        return _rotation_view(store, get_rotation(store, int(row["id"])))


def cancel_rotation(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Cancel a planned rotation, freeing its dates and area."""
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_rotation(store, ref)
        if row["status"] != "planned":
            raise TransitionError(f"rotation is {row['status']}, not planned")
        store.execute(
            "UPDATE apprentices_rotations SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        store.audit(
            actor,
            "apprentice.rotation.cancel",
            "apprentices_rotations",
            int(row["id"]),
            {"code": row["code"], "reason": reason, "on": on.isoformat()},
        )
        return _rotation_view(store, get_rotation(store, int(row["id"])))


def list_rotations(
    store: Store,
    *,
    apprentice_ref: Ref | None = None,
    area: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if area is not None:
        require_choice(area, AREAS, "rotation area")
    if status is not None:
        require_choice(
            status, ("planned", "signed_off", "cancelled"), "rotation status"
        )
    sql = "SELECT * FROM apprentices_rotations WHERE 1 = 1"
    params: list[Any] = []
    if apprentice_ref is not None:
        sql += " AND apprentice_id = ?"
        params.append(get_apprentice(store, apprentice_ref)["id"])
    if area is not None:
        sql += " AND area = ?"
        params.append(area)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY starts_on, code"
    return [_rotation_view(store, row) for row in store.all(sql, tuple(params))]


def _check_otj_values(contracted_hundredths: int, otj_hundredths: int) -> None:
    require_int_range(contracted_hundredths, what="contracted hours", low=1, high=40000)
    require_int_range(otj_hundredths, what="off-the-job hours", low=0, high=40000)
    if otj_hundredths > contracted_hundredths:
        raise ValidationError(
            "off-the-job hours cannot exceed contracted hours for the month"
        )


def log_otj(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    period_start: date,
    contracted_hundredths: int,
    otj_hundredths: int,
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Log one month's contracted and off-the-job hours.

    The month must fall inside the apprenticeship and not be wholly
    spent on a break; one log per month, amended rather than
    duplicated when the figures are corrected.
    """
    actor = require_actor(actor)
    _check_otj_values(contracted_hundredths, otj_hundredths)
    if period_start.day != 1:
        raise ValidationError("period start must be the first of a month")
    on = on or date.today()
    if period_start > on:
        raise ValidationError("cannot log off-the-job hours for a future month")
    with store.write():
        row = get_apprentice(store, ref)
        if row["status"] != "on_programme":
            raise TransitionError(
                f"apprentice is {row['status']}; off-the-job logging needs"
                " on_programme"
            )
        start = _start_on(row)
        end, _days = _derived_end(store, row, on)
        period_end = add_months(period_start, 1) - timedelta(days=1)
        if period_end < start or period_start > end:
            raise ConflictError(
                f"period {period_start.isoformat()} sits outside the"
                f" apprenticeship {start.isoformat()} to {end.isoformat()}"
            )
        for item in _breaks(store, int(row["id"])):
            break_end = (
                parse_stored_date(item["returned_on"])
                if item["returned_on"]
                else parse_stored_date(item["expected_return_on"])
            )
            if (
                parse_stored_date(item["started_on"]) <= period_start
                and break_end > period_end
            ):
                raise ConflictError(
                    f"period {period_start.isoformat()} is wholly inside"
                    f" break {item['code']}; no contracted hours to log"
                )
        code = next_code(store, "apprentices_otj", "APOT")
        try:
            otj_id = store.execute(
                "INSERT INTO apprentices_otj (code, apprentice_id,"
                " period_start, contracted_hundredths, otj_hundredths,"
                " notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    row["id"],
                    period_start.isoformat(),
                    contracted_hundredths,
                    otj_hundredths,
                    notes.strip()[:300],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc,
                f"off-the-job hours already logged for {row['code']}"
                f" in {period_start.isoformat()}; amend them instead",
            ) from exc
        store.audit(
            actor,
            "apprentice.otj.log",
            "apprentices_otj",
            otj_id,
            {
                "code": code,
                "apprentice": row["code"],
                "period_start": period_start.isoformat(),
            },
        )
        programme = get_programme(store, int(row["programme_id"]))
        logged = store.one("SELECT * FROM apprentices_otj WHERE id = ?", (otj_id,))
        if logged is None:  # pragma: no cover - just inserted
            raise NotFoundError("off-the-job log vanished")
        return {
            "log": _otj_view(logged),
            "apprentice": row["code"],
            "summary": _otj_summary(store, row, programme),
        }


def amend_otj(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    period_start: date,
    contracted_hundredths: int,
    otj_hundredths: int,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Correct a month's hours, with the reason kept on the log."""
    actor = require_actor(actor)
    _check_otj_values(contracted_hundredths, otj_hundredths)
    reason = require_text(reason, what="amend reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        if row["status"] in TERMINAL_STATUSES:
            raise TransitionError(f"apprentice is {row['status']}; hours are closed")
        logged = store.one(
            "SELECT * FROM apprentices_otj WHERE apprentice_id = ?"
            " AND period_start = ?",
            (row["id"], period_start.isoformat()),
        )
        if logged is None:
            raise NotFoundError(
                f"no off-the-job log for {row['code']}"
                f" in {period_start.isoformat()}"
            )
        store.execute(
            "UPDATE apprentices_otj SET contracted_hundredths = ?,"
            " otj_hundredths = ?, amended_reason = ? WHERE id = ?",
            (contracted_hundredths, otj_hundredths, reason, logged["id"]),
        )
        store.audit(
            actor,
            "apprentice.otj.amend",
            "apprentices_otj",
            int(logged["id"]),
            {"code": logged["code"], "apprentice": row["code"], "reason": reason},
        )
        programme = get_programme(store, int(row["programme_id"]))
        updated = store.one(
            "SELECT * FROM apprentices_otj WHERE id = ?", (logged["id"],)
        )
        if updated is None:  # pragma: no cover - just updated
            raise NotFoundError("off-the-job log vanished")
        return {
            "log": _otj_view(updated),
            "apprentice": row["code"],
            "summary": _otj_summary(store, row, programme),
            "amended_on": on.isoformat(),
        }


def list_otj(store: Store, ref: Ref) -> dict[str, Any]:
    """One apprentice's monthly logs with the derived summary."""
    row = get_apprentice(store, ref)
    programme = get_programme(store, int(row["programme_id"]))
    logs = child_rows(
        store, "apprentices_otj", "apprentice_id", int(row["id"]), "period_start, id"
    )
    return {
        "apprentice": row["code"],
        "logs": [_otj_view(item) for item in logs],
        "count": len(logs),
        "summary": _otj_summary(store, row, programme),
    }


def add_review(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reviewer_ref: Ref,
    progress_percent: int,
    rag: str,
    targets: str = "",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Record a progress review; the next due date derives from it."""
    actor = require_actor(actor)
    require_int_range(progress_percent, what="progress percent", low=0, high=100)
    require_choice(rag, RAG_STATUSES, "review RAG status")
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        if row["status"] != "on_programme":
            raise TransitionError(
                f"apprentice is {row['status']}; reviews need on_programme"
            )
        reviewer = _require_active_person(store, reviewer_ref, what="reviewer")
        if int(reviewer["id"]) == int(row["person_id"]):
            raise ValidationError("an apprentice cannot review themselves")
        if on < _start_on(row):
            raise ValidationError("a review cannot precede the apprenticeship start")
        latest = _reviews(store, int(row["id"]))
        if latest and on <= parse_stored_date(latest[-1]["reviewed_on"]):
            raise ConflictError(
                f"latest review is {latest[-1]['reviewed_on']};"
                " a new review must be later"
            )
        code = next_code(store, "apprentices_reviews", "APRV")
        try:
            review_id = store.execute(
                "INSERT INTO apprentices_reviews (code, apprentice_id,"
                " reviewer_person_id, reviewed_on, progress_percent, rag,"
                " targets, notes, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    code,
                    row["id"],
                    reviewer["id"],
                    on.isoformat(),
                    progress_percent,
                    rag,
                    targets.strip()[:500],
                    notes.strip()[:500],
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc, f"a review already exists for {row['code']} on {on.isoformat()}"
            ) from exc
        store.audit(
            actor,
            "apprentice.review.add",
            "apprentices_reviews",
            review_id,
            {
                "code": code,
                "apprentice": row["code"],
                "progress_percent": progress_percent,
                "rag": rag,
            },
        )
        stored = store.one(
            "SELECT * FROM apprentices_reviews WHERE id = ?", (review_id,)
        )
        if stored is None:  # pragma: no cover - just inserted
            raise NotFoundError("review vanished")
        return _review_view(store, stored)


def list_reviews(
    store: Store, *, apprentice_ref: Ref | None = None, rag: str | None = None
) -> list[dict[str, Any]]:
    if rag is not None:
        require_choice(rag, RAG_STATUSES, "review RAG status")
    sql = "SELECT * FROM apprentices_reviews WHERE 1 = 1"
    params: list[Any] = []
    if apprentice_ref is not None:
        sql += " AND apprentice_id = ?"
        params.append(get_apprentice(store, apprentice_ref)["id"])
    if rag is not None:
        sql += " AND rag = ?"
        params.append(rag)
    sql += " ORDER BY reviewed_on, code"
    return [_review_view(store, row) for row in store.all(sql, tuple(params))]


def _month_index(start: date, period_start: date) -> int:
    """Zero-based funding month of ``period_start`` from the start month."""
    return (period_start.year - start.year) * 12 + (period_start.month - start.month)


def _break_overlap_days(
    breaks: list[dict[str, Any]], period_start: date, period_end: date
) -> int:
    """Days of [period_start, period_end] spent on a break."""
    total = 0
    for item in breaks:
        started = parse_stored_date(item["started_on"])
        ended = (
            parse_stored_date(item["returned_on"])
            if item["returned_on"]
            else parse_stored_date(item["expected_return_on"])
        )
        overlap_start = max(started, period_start)
        overlap_end = min(ended, period_end + timedelta(days=1))
        total += max(0, (overlap_end - overlap_start).days)
    return total


def funding_schedule(
    store: Store, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """The derived monthly schedule with each month's claim state."""
    on = on or date.today()
    row = get_apprentice(store, ref)
    programme = get_programme(store, int(row["programme_id"]))
    split = funding_split(
        int(row["funding_cap_cents"]),
        int(row["effective_duration_months"]),
        int(programme["completion_percent"]),
    )
    instalments: list[int] = split["instalments_cents"]
    start = _start_on(row)
    first_period = date(start.year, start.month, 1)
    claims = {
        str(item["period_start"]): item
        for item in child_rows(
            store,
            "apprentices_funding",
            "apprentice_id",
            int(row["id"]),
            "claimed_on, id",
        )
        if item["kind"] == "monthly" and item["status"] != "reversed"
    }
    breaks = _breaks(store, int(row["id"]))
    months: list[dict[str, Any]] = []
    for index, amount in enumerate(instalments):
        period = add_months(first_period, index)
        period_end = add_months(period, 1) - timedelta(days=1)
        days_in_month = (period_end - period).days + 1
        break_days = _break_overlap_days(breaks, period, period_end)
        active_days = days_in_month - break_days
        claimable = amount * active_days // days_in_month
        claim = claims.get(period.isoformat())
        employer, levy = co_investment_split(
            claimable, int(row["co_investment_percent"])
        )
        months.append(
            {
                "index": index,
                "period_start": period.isoformat(),
                "instalment_cents": amount,
                "instalment": format_money(amount),
                "days_in_month": days_in_month,
                "break_days": break_days,
                "active_days": active_days,
                "claimable_cents": claimable,
                "claimable": format_money(claimable),
                "employer_cents": employer,
                "levy_cents": levy,
                "claim": claim["code"] if claim else None,
                "claim_status": claim["status"] if claim else None,
                "claimed_cents": int(claim["amount_cents"]) if claim else 0,
                "due": bool(period <= on and claim is None and claimable > 0),
            }
        )
    return {
        "apprentice": row["code"],
        "status": row["status"],
        "funding_cap_cents": row["funding_cap_cents"],
        "on_programme_cents": split["on_programme_cents"],
        "completion_withheld_cents": split["completion_cents"],
        "completion_withheld": format_money(int(split["completion_cents"])),
        "co_investment_percent": row["co_investment_percent"],
        "months": months,
        "summary": _funding_summary(store, row, programme),
    }


def claim_funding(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    kind: str = "monthly",
    period_start: date | None = None,
    on: date | None = None,
) -> dict[str, Any]:
    """Claim one month's instalment, or the completion payment.

    The amount is always derived -- instalment pro-rated by the
    month's active days, or the withheld completion share -- and
    splits between employer co-investment and levy.  Withdrawal,
    failure and completion stop monthly claims; the completion
    payment exists only once the apprenticeship is completed.
    """
    actor = require_actor(actor)
    require_choice(kind, ("monthly", "completion"), "funding kind")
    on = on or date.today()
    if kind == "monthly":
        if period_start is None:
            raise ValidationError("a monthly claim needs a period start")
        if period_start.day != 1:
            raise ValidationError("period start must be the first of a month")
        if period_start > on:
            raise ValidationError("cannot claim funding for a future month")
    elif period_start is not None:
        raise ValidationError("a completion claim has no period start")
    with store.write():
        row = get_apprentice(store, ref)
        programme = get_programme(store, int(row["programme_id"]))
        split = funding_split(
            int(row["funding_cap_cents"]),
            int(row["effective_duration_months"]),
            int(programme["completion_percent"]),
        )
        instalment_index: int | None = None
        if kind == "completion":
            if row["status"] != "completed":
                raise ConflictError(
                    "the completion payment is released only on completion;"
                    f" {row['code']} is {row['status']}"
                )
            amount = int(split["completion_cents"])
        else:
            if period_start is None:  # pragma: no cover - checked above
                raise ValidationError("a monthly claim needs a period start")
            if row["status"] not in (
                "on_programme",
                "break_in_learning",
                "gateway",
                "end_point_assessment",
            ):
                raise ConflictError(
                    f"funding is stopped: {row['code']} is {row['status']}"
                )
            index = _month_index(_start_on(row), period_start)
            instalments: list[int] = split["instalments_cents"]
            if not 0 <= index < len(instalments):
                raise ConflictError(
                    f"period {period_start.isoformat()} is month {index + 1}"
                    f" of a {len(instalments)}-month funding schedule;"
                    " there is no instalment for it"
                )
            instalment_index = index
            period_end = add_months(period_start, 1) - timedelta(days=1)
            days_in_month = (period_end - period_start).days + 1
            break_days = _break_overlap_days(
                _breaks(store, int(row["id"])), period_start, period_end
            )
            active_days = days_in_month - break_days
            if active_days <= 0:
                raise ConflictError(
                    f"period {period_start.isoformat()} was wholly on a"
                    " break; funding is paused for that month"
                )
            amount = instalments[index] * active_days // days_in_month
            if amount <= 0:  # pragma: no cover - instalments dwarf a month
                raise ConflictError("the pro-rated instalment rounds to nothing")
        summary = _funding_summary(store, row, programme)
        if int(summary["claimed_cents"]) + amount > int(row["funding_cap_cents"]):
            raise ConflictError(
                f"claiming {format_money(amount)} would take funding to"
                f" {format_money(int(summary['claimed_cents']) + amount)},"
                f" past the {format_money(int(row['funding_cap_cents']))} cap"
            )
        employer, levy = co_investment_split(amount, int(row["co_investment_percent"]))
        code = next_code(store, "apprentices_funding", "APFU")
        try:
            claim_id = store.execute(
                "INSERT INTO apprentices_funding (code, apprentice_id, kind,"
                " period_start, instalment_index, amount_cents,"
                " employer_cents, levy_cents, status, claimed_on,"
                " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'claimed',"
                " ?, ?)",
                (
                    code,
                    row["id"],
                    kind,
                    period_start.isoformat() if period_start else None,
                    instalment_index,
                    amount,
                    employer,
                    levy,
                    on.isoformat(),
                    now_iso(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise conflict_or_validation(
                exc,
                f"{kind} funding already claimed for {row['code']}"
                + (
                    f" in {period_start.isoformat()}"
                    if period_start is not None
                    else ""
                ),
            ) from exc
        store.audit(
            actor,
            "apprentice.funding.claim",
            "apprentices_funding",
            claim_id,
            {
                "code": code,
                "apprentice": row["code"],
                "kind": kind,
                "amount_cents": amount,
            },
        )
        return _funding_view(store, get_funding_claim(store, claim_id))


def pay_funding(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    payment_ref: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Mark a claim paid against a payment reference."""
    actor = require_actor(actor)
    payment_ref = require_text(payment_ref, what="payment reference", max_len=120)
    on = on or date.today()
    with store.write():
        row = get_funding_claim(store, ref)
        if row["status"] != "claimed":
            raise TransitionError(f"funding claim is {row['status']}, not claimed")
        if on < parse_stored_date(row["claimed_on"]):
            raise ValidationError("payment cannot precede the claim")
        store.execute(
            "UPDATE apprentices_funding SET status = 'paid', paid_on = ?,"
            " payment_ref = ? WHERE id = ?",
            (on.isoformat(), payment_ref, row["id"]),
        )
        store.audit(
            actor,
            "apprentice.funding.pay",
            "apprentices_funding",
            int(row["id"]),
            {"code": row["code"], "payment_ref": payment_ref},
        )
        return _funding_view(store, get_funding_claim(store, int(row["id"])))


def reverse_funding(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Reverse a claim, freeing its month to be claimed again."""
    actor = require_actor(actor)
    reason = require_text(reason, what="reversal reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_funding_claim(store, ref)
        if row["status"] == "reversed":
            raise TransitionError("funding claim is already reversed")
        if on < parse_stored_date(row["claimed_on"]):
            raise ValidationError("reversal cannot precede the claim")
        store.execute(
            "UPDATE apprentices_funding SET status = 'reversed',"
            " paid_on = NULL, payment_ref = '', reversed_on = ?,"
            " reversal_reason = ? WHERE id = ?",
            (on.isoformat(), reason, row["id"]),
        )
        store.audit(
            actor,
            "apprentice.funding.reverse",
            "apprentices_funding",
            int(row["id"]),
            {"code": row["code"], "reason": reason},
        )
        return _funding_view(store, get_funding_claim(store, int(row["id"])))


def list_funding(
    store: Store,
    *,
    apprentice_ref: Ref | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if kind is not None:
        require_choice(kind, ("monthly", "completion"), "funding kind")
    if status is not None:
        require_choice(status, ("claimed", "paid", "reversed"), "funding status")
    sql = "SELECT * FROM apprentices_funding WHERE 1 = 1"
    params: list[Any] = []
    if apprentice_ref is not None:
        sql += " AND apprentice_id = ?"
        params.append(get_apprentice(store, apprentice_ref)["id"])
    if kind is not None:
        sql += " AND kind = ?"
        params.append(kind)
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY claimed_on, code"
    return [_funding_view(store, row) for row in store.all(sql, tuple(params))]


def gateway_check(store: Store, ref: Ref, *, on: date | None = None) -> dict[str, Any]:
    """Whether gateway may be entered, and exactly what blocks it."""
    on = on or date.today()
    row = get_apprentice(store, ref)
    programme = get_programme(store, int(row["programme_id"]))
    blockers, warnings = _gateway_blockers(store, row, programme, on)
    end, _days = _derived_end(store, row, on)
    return {
        "apprentice": row["code"],
        "status": row["status"],
        "ready": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "planned_end_on": end.isoformat(),
        "checked_on": on.isoformat(),
    }


def enter_gateway(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    """Enter gateway, only when every gate check passes."""
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_apprentice(store, ref)
        check_transition(
            "apprentice", str(row["status"]), "gateway", APPRENTICE_STATUSES
        )
        programme = get_programme(store, int(row["programme_id"]))
        blockers, _warnings = _gateway_blockers(store, row, programme, on)
        if blockers:
            raise ConflictError("gateway is blocked: " + "; ".join(blockers))
        store.execute(
            "UPDATE apprentices_apprentices SET status = 'gateway',"
            " gateway_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "apprentice.gateway.enter",
            "apprentices_apprentices",
            int(row["id"]),
            {"code": row["code"], "gateway_on": on.isoformat()},
        )
        return _apprentice_view(store, get_apprentice(store, int(row["id"])), on)


def _check_assessor_independence(
    store: Store, row: dict[str, Any], assessor_name: str
) -> None:
    """The assessor is nobody who trained, mentored or reviewed them."""
    candidate = assessor_name.strip().lower()
    involved: list[tuple[str, str]] = []
    person = get_person(store, int(row["person_id"]))
    involved.append(("the apprentice", str(person["name"])))
    if row["mentor_person_id"] is not None:
        mentor = get_person(store, int(row["mentor_person_id"]))
        involved.append(("the mentor", str(mentor["name"])))
    for item in child_rows(
        store, "apprentices_rotations", "apprentice_id", int(row["id"]), "starts_on, id"
    ):
        supervisor = get_person(store, int(item["supervisor_person_id"]))
        involved.append(
            (f"rotation {item['code']} supervisor", str(supervisor["name"]))
        )
    for item in _reviews(store, int(row["id"])):
        reviewer = get_person(store, int(item["reviewer_person_id"]))
        involved.append((f"review {item['code']} reviewer", str(reviewer["name"])))
    for role, name in involved:
        if candidate == name.strip().lower():
            raise ConflictError(
                f"end-point assessor must be independent: {assessor_name!r}"
                f" is {role}"
            )


def book_assessment(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    assessor_name: str,
    scheduled_on: date,
    assessor_org: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Book the end-point assessment with an independent assessor."""
    actor = require_actor(actor)
    assessor_name = require_text(assessor_name, what="assessor name", max_len=120)
    on = on or date.today()
    if scheduled_on < on:
        raise ValidationError("assessment cannot be scheduled in the past")
    with store.write():
        row = get_apprentice(store, ref)
        check_transition(
            "apprentice",
            str(row["status"]),
            "end_point_assessment",
            APPRENTICE_STATUSES,
        )
        programme = get_programme(store, int(row["programme_id"]))
        _check_assessor_independence(store, row, assessor_name)
        attempts = [
            item
            for item in child_rows(
                store,
                "apprentices_assessments",
                "apprentice_id",
                int(row["id"]),
                "attempt_no, id",
            )
            if item["status"] != "cancelled"
        ]
        if any(item["status"] == "booked" for item in attempts):
            raise ConflictError(f"{row['code']} already has an assessment booked")
        if len(attempts) >= int(programme["max_epa_attempts"]):
            raise ConflictError(
                f"{row['code']} has used all"
                f" {programme['max_epa_attempts']} assessment attempt(s)"
            )
        failed = [item for item in attempts if item["status"] == "failed"]
        if failed:
            earliest = parse_stored_date(failed[-1]["assessed_on"]) + timedelta(
                days=RESIT_GAP_DAYS
            )
            if scheduled_on < earliest:
                raise ConflictError(
                    f"a resit is at least {RESIT_GAP_DAYS} days after the"
                    f" fail on {failed[-1]['assessed_on']}; earliest"
                    f" {earliest.isoformat()}"
                )
        code = next_code(store, "apprentices_assessments", "APAS")
        assessment_id = store.execute(
            "INSERT INTO apprentices_assessments (code, apprentice_id,"
            " attempt_no, assessor_name, assessor_org, booked_on,"
            " scheduled_on, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'booked', ?)",
            (
                code,
                row["id"],
                len(attempts) + 1,
                assessor_name,
                assessor_org.strip()[:160],
                on.isoformat(),
                scheduled_on.isoformat(),
                now_iso(),
            ),
        )
        store.execute(
            "UPDATE apprentices_apprentices"
            " SET status = 'end_point_assessment' WHERE id = ?",
            (row["id"],),
        )
        store.audit(
            actor,
            "apprentice.epa.book",
            "apprentices_assessments",
            assessment_id,
            {
                "code": code,
                "apprentice": row["code"],
                "attempt_no": len(attempts) + 1,
                "assessor": assessor_name,
            },
        )
        return _assessment_view(store, get_assessment(store, assessment_id))


def record_assessment_result(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    result: str,
    certificate_ref: str = "",
    feedback: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    """Record the EPA result: pass completes, fail resits or fails.

    A pass needs the certificate reference and completes the
    apprenticeship on the assessment date; a fail returns the
    apprentice to gateway while attempts remain, and fails the
    apprenticeship when they run out.
    """
    actor = require_actor(actor)
    require_choice(result, EPA_GRADES, "assessment result")
    certificate_ref = certificate_ref.strip()[:120]
    if result in PASS_GRADES and not certificate_ref:
        raise ValidationError("a pass needs the certificate reference")
    if result == "fail" and certificate_ref:
        raise ValidationError("a fail issues no certificate")
    on = on or date.today()
    with store.write():
        row = get_assessment(store, ref)
        if row["status"] != "booked":
            raise TransitionError(f"assessment is {row['status']}, not booked")
        if on < parse_stored_date(row["scheduled_on"]):
            raise ValidationError(
                f"assessment is scheduled {row['scheduled_on']};"
                " its result cannot precede it"
            )
        apprentice = get_apprentice(store, int(row["apprentice_id"]))
        if apprentice["status"] != "end_point_assessment":
            raise TransitionError(
                f"apprentice is {apprentice['status']}," " not in end-point assessment"
            )
        _check_assessor_independence(store, apprentice, str(row["assessor_name"]))
        programme = get_programme(store, int(apprentice["programme_id"]))
        if result in PASS_GRADES:
            duplicate = store.one(
                "SELECT code FROM apprentices_apprentices"
                " WHERE certificate_ref = ? AND id <> ?",
                (certificate_ref, apprentice["id"]),
            )
            if duplicate is not None:
                raise ConflictError(
                    f"certificate {certificate_ref!r} already issued"
                    f" to {duplicate['code']}"
                )
            store.execute(
                "UPDATE apprentices_assessments SET status = 'passed',"
                " result = ?, assessed_on = ?, feedback = ? WHERE id = ?",
                (result, on.isoformat(), feedback.strip()[:500], row["id"]),
            )
            store.execute(
                "UPDATE apprentices_apprentices SET status = 'completed',"
                " completed_on = ?, certificate_ref = ?,"
                " completion_grade = ? WHERE id = ?",
                (on.isoformat(), certificate_ref, result, apprentice["id"]),
            )
            outcome = "completed"
        else:
            store.execute(
                "UPDATE apprentices_assessments SET status = 'failed',"
                " result = 'fail', assessed_on = ?, feedback = ? WHERE id = ?",
                (on.isoformat(), feedback.strip()[:500], row["id"]),
            )
            attempts_used = int(row["attempt_no"])
            if attempts_used >= int(programme["max_epa_attempts"]):
                store.execute(
                    "UPDATE apprentices_apprentices SET status = 'failed',"
                    " failed_on = ? WHERE id = ?",
                    (on.isoformat(), apprentice["id"]),
                )
                outcome = "failed"
            else:
                store.execute(
                    "UPDATE apprentices_apprentices SET status = 'gateway'"
                    " WHERE id = ?",
                    (apprentice["id"],),
                )
                outcome = "gateway"
        store.audit(
            actor,
            "apprentice.epa.result",
            "apprentices_assessments",
            int(row["id"]),
            {
                "code": row["code"],
                "apprentice": apprentice["code"],
                "result": result,
                "outcome": outcome,
            },
        )
        view = _assessment_view(store, get_assessment(store, int(row["id"])))
        view["apprentice_status"] = outcome
        view["certificate_ref"] = certificate_ref if result in PASS_GRADES else ""
        return view


def cancel_assessment(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    reason: str,
    on: date | None = None,
) -> dict[str, Any]:
    """Cancel a booking; it consumes no attempt and gateway reopens."""
    actor = require_actor(actor)
    reason = require_text(reason, what="cancel reason", max_len=300)
    on = on or date.today()
    with store.write():
        row = get_assessment(store, ref)
        if row["status"] != "booked":
            raise TransitionError(f"assessment is {row['status']}, not booked")
        apprentice = get_apprentice(store, int(row["apprentice_id"]))
        store.execute(
            "UPDATE apprentices_assessments SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (reason, row["id"]),
        )
        if apprentice["status"] == "end_point_assessment":
            store.execute(
                "UPDATE apprentices_apprentices SET status = 'gateway'" " WHERE id = ?",
                (apprentice["id"],),
            )
        store.audit(
            actor,
            "apprentice.epa.cancel",
            "apprentices_assessments",
            int(row["id"]),
            {
                "code": row["code"],
                "apprentice": apprentice["code"],
                "reason": reason,
                "on": on.isoformat(),
            },
        )
        return _assessment_view(store, get_assessment(store, int(row["id"])))


def list_assessments(
    store: Store,
    *,
    apprentice_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(
            status, ("booked", "passed", "failed", "cancelled"), "assessment status"
        )
    sql = "SELECT * FROM apprentices_assessments WHERE 1 = 1"
    params: list[Any] = []
    if apprentice_ref is not None:
        sql += " AND apprentice_id = ?"
        params.append(get_apprentice(store, apprentice_ref)["id"])
    if status is not None:
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY scheduled_on, code"
    return [_assessment_view(store, row) for row in store.all(sql, tuple(params))]


def due_list(
    store: Store, *, on: date | None = None, within_days: int = 90
) -> dict[str, Any]:
    """Reviews, planned ends, breaks, assessments and claims falling due."""
    require_int_range(within_days, what="within_days", low=0, high=3650)
    on = on or date.today()
    horizon = on + timedelta(days=within_days)
    reviews_due: list[dict[str, Any]] = []
    planned_ends: list[dict[str, Any]] = []
    breaks_returning: list[dict[str, Any]] = []
    otj_shortfalls: list[dict[str, Any]] = []
    gateway_ready: list[dict[str, Any]] = []
    unclaimed: list[dict[str, Any]] = []
    for row in store.all("SELECT * FROM apprentices_apprentices ORDER BY code"):
        programme = get_programme(store, int(row["programme_id"]))
        view = _apprentice_view(store, row, on)
        if (
            view["next_review_due"]
            and parse_stored_date(view["next_review_due"]) <= horizon
        ):
            reviews_due.append(
                {
                    "apprentice": row["code"],
                    "person": view["person"],
                    "mentor": view["mentor"],
                    "next_review_due": view["next_review_due"],
                    "review_overdue": view["review_overdue"],
                }
            )
        if (
            row["status"] in LIVE_STATUSES
            and parse_stored_date(view["planned_end_on"]) <= horizon
        ):
            planned_ends.append(
                {
                    "apprentice": row["code"],
                    "status": row["status"],
                    "planned_end_on": view["planned_end_on"],
                    "overdue_planned_end": view["overdue_planned_end"],
                }
            )
        for item in _breaks(store, int(row["id"])):
            if (
                item["returned_on"] is None
                and parse_stored_date(item["expected_return_on"]) <= horizon
            ):
                breaks_returning.append(
                    {"apprentice": row["code"], **_break_view(item, on)}
                )
        otj = _otj_summary(store, row, programme)
        if (
            row["status"] in ("on_programme", "break_in_learning", "gateway")
            and otj["months_logged"]
            and not otj["requirement_met"]
        ):
            otj_shortfalls.append(
                {
                    "apprentice": row["code"],
                    "otj_percent": otj["otj_percent"],
                    "required_percent": otj["required_percent"],
                    "shortfall_hours": otj["shortfall_hours"],
                }
            )
        if view["gateway_ready"]:
            gateway_ready.append(
                {"apprentice": row["code"], "planned_end_on": view["planned_end_on"]}
            )
        if row["status"] in (
            "on_programme",
            "break_in_learning",
            "gateway",
            "end_point_assessment",
        ):
            schedule = funding_schedule(store, int(row["id"]), on=on)
            for month in schedule["months"]:
                if month["due"] and parse_stored_date(month["period_start"]) <= on:
                    unclaimed.append(
                        {
                            "apprentice": row["code"],
                            "period_start": month["period_start"],
                            "claimable_cents": month["claimable_cents"],
                            "claimable": month["claimable"],
                        }
                    )
    assessments_due = [
        view
        for view in list_assessments(store, status="booked")
        if parse_stored_date(view["scheduled_on"]) <= horizon
    ]
    return {
        "on": on.isoformat(),
        "within_days": within_days,
        "reviews_due": reviews_due,
        "overdue_reviews": sum(1 for item in reviews_due if item["review_overdue"]),
        "planned_ends": planned_ends,
        "breaks_returning": breaks_returning,
        "assessments_due": assessments_due,
        "otj_shortfalls": otj_shortfalls,
        "gateway_ready": gateway_ready,
        "unclaimed_funding": unclaimed,
        "unclaimed_cents": sum(int(item["claimable_cents"]) for item in unclaimed),
    }


def report(store: Store, *, on: date | None = None) -> dict[str, Any]:
    """Cohort, completion, funding and compliance totals."""
    on = on or date.today()
    programmes = store.all("SELECT * FROM apprentices_programmes ORDER BY code")
    apprentices = store.all("SELECT * FROM apprentices_apprentices ORDER BY code")
    by_status = {
        status: sum(1 for row in apprentices if row["status"] == status)
        for status in APPRENTICE_STATUSES
    }
    completed = by_status["completed"]
    finished = completed + by_status["withdrawn"] + by_status["failed"]
    grades = {
        grade: sum(1 for row in apprentices if row["completion_grade"] == grade)
        for grade in PASS_GRADES
    }
    by_programme: list[dict[str, Any]] = []
    for programme in programmes:
        cohort = [row for row in apprentices if row["programme_id"] == programme["id"]]
        by_programme.append(
            {
                "programme": programme["code"],
                "name": programme["name"],
                "level": programme["level"],
                "status": programme["status"],
                "apprentices": len(cohort),
                "live": sum(1 for row in cohort if row["status"] in LIVE_STATUSES),
                "completed": sum(1 for row in cohort if row["status"] == "completed"),
                "withdrawn": sum(1 for row in cohort if row["status"] == "withdrawn"),
                "failed": sum(1 for row in cohort if row["status"] == "failed"),
            }
        )
    cap_total = claimed_total = paid_total = 0
    employer_total = levy_total = withheld_total = released_total = 0
    overdue_reviews: list[dict[str, Any]] = []
    otj_shortfalls: list[dict[str, Any]] = []
    gateway_ready = 0
    mentor_loads: dict[str, int] = {}
    for row in apprentices:
        programme = get_programme(store, int(row["programme_id"]))
        funding = _funding_summary(store, row, programme)
        cap_total += int(funding["funding_cap_cents"])
        claimed_total += int(funding["claimed_cents"])
        paid_total += int(funding["paid_cents"])
        employer_total += int(funding["employer_cents"])
        levy_total += int(funding["levy_cents"])
        withheld_total += int(funding["completion_withheld_cents"])
        released_total += int(funding["completion_claimed_cents"])
        view = _apprentice_view(store, row, on)
        if view["review_overdue"]:
            overdue_reviews.append(
                {
                    "apprentice": row["code"],
                    "mentor": view["mentor"],
                    "next_review_due": view["next_review_due"],
                }
            )
        otj = _otj_summary(store, row, programme)
        if (
            row["status"] in ("on_programme", "break_in_learning", "gateway")
            and otj["months_logged"]
            and not otj["requirement_met"]
        ):
            otj_shortfalls.append(
                {
                    "apprentice": row["code"],
                    "otj_percent": otj["otj_percent"],
                    "required_percent": otj["required_percent"],
                    "shortfall_hours": otj["shortfall_hours"],
                }
            )
        if view["gateway_ready"]:
            gateway_ready += 1
        if row["status"] in LIVE_STATUSES and row["mentor_person_id"] is not None:
            mentor = person_code(store, row["mentor_person_id"]) or ""
            mentor_loads[mentor] = mentor_loads.get(mentor, 0) + 1
    return {
        "on": on.isoformat(),
        "programmes": len(programmes),
        "apprentices": len(apprentices),
        "by_status": by_status,
        "by_programme": by_programme,
        "completion_rate_percent": (
            round(completed * 100 / finished, 1) if finished else None
        ),
        "completion_grades": grades,
        "gateway_ready": gateway_ready,
        "mentor_loads": mentor_loads,
        "mentor_capacity": MENTOR_CAPACITY,
        "overdue_reviews": overdue_reviews,
        "otj_shortfalls": otj_shortfalls,
        "funding_cap_cents": cap_total,
        "funding_cap": format_money(cap_total),
        "funding_claimed_cents": claimed_total,
        "funding_claimed": format_money(claimed_total),
        "funding_paid_cents": paid_total,
        "funding_paid": format_money(paid_total),
        "employer_cents": employer_total,
        "levy_cents": levy_total,
        "completion_withheld_cents": withheld_total,
        "completion_released_cents": released_total,
        "completion_released": format_money(released_total),
    }
