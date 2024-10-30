"""CLI handlers for heritage engineering apprenticeships."""

from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
from typing import Any

from . import apprentices
from .errors import ValidationError
from .handler_helpers import optional_on
from .store import Store
from .values import parse_date, parse_money_cents


def _hours_hundredths(text: str) -> int:
    """Parse hours like ``37.5`` into integer hundredths."""
    try:
        value = Decimal(text.strip())
    except (InvalidOperation, AttributeError) as exc:
        raise ValidationError(f"invalid hours: {text!r}") from exc
    if not value.is_finite():
        raise ValidationError(f"invalid hours: {text!r}")
    hundredths = value * 100
    if hundredths != hundredths.to_integral_value():
        raise ValidationError(f"hours are finer than 0.01: {text!r}")
    return int(hundredths)


def _areas(text: str | None) -> list[str] | None:
    if not text:
        return None
    return [area.strip() for area in text.split(",") if area.strip()]


def _rules(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.rules()


def _programme_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.add_programme(
        store,
        args.actor,
        name=args.name,
        level=args.level,
        duration_months=args.duration_months,
        funding_cap_cents=parse_money_cents(args.funding_cap),
        standard_ref=args.standard_ref or "",
        otj_percent=args.otj_percent if args.otj_percent is not None else 20,
        review_interval_weeks=(
            args.review_weeks if args.review_weeks is not None else 12
        ),
        completion_percent=(
            args.completion_percent if args.completion_percent is not None else 20
        ),
        required_areas=_areas(args.required_areas),
        english_level=args.english_level if args.english_level is not None else 1,
        maths_level=args.maths_level if args.maths_level is not None else 1,
        max_epa_attempts=(
            args.max_epa_attempts if args.max_epa_attempts is not None else 3
        ),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _programme_retire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.retire_programme(
        store, args.actor, args.programme, reason=args.reason, on=optional_on(args)
    )


def _programme_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = apprentices.list_programmes(store, status=args.status, level=args.level)
    return {"programmes": rows, "count": len(rows)}


def _programme_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.show_programme(store, args.programme)


def _apply(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.apply_apprentice(
        store,
        args.actor,
        programme_ref=args.programme,
        person_ref=args.person,
        employer_name=args.employer,
        planned_start_on=parse_date(args.planned_start),
        mentor_ref=args.mentor,
        prior_learning_months=(
            args.prior_learning_months if args.prior_learning_months is not None else 0
        ),
        prior_learning_justification=args.prior_learning_justification or "",
        co_investment_percent=(
            args.co_investment_percent if args.co_investment_percent is not None else 5
        ),
        contracted_hours_hundredths=(
            _hours_hundredths(args.contracted_hours) if args.contracted_hours else 3750
        ),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _assign_mentor(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.assign_mentor(
        store,
        args.actor,
        args.apprentice,
        mentor_ref=args.mentor,
        on=optional_on(args),
    )


def _start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.start_apprentice(
        store, args.actor, args.apprentice, on=optional_on(args)
    )


def _break_start(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.start_break(
        store,
        args.actor,
        args.apprentice,
        reason=args.reason,
        expected_return_on=parse_date(args.expected_return),
        on=optional_on(args),
    )


def _break_return(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.return_from_break(
        store,
        args.actor,
        args.apprentice,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.withdraw_apprentice(
        store, args.actor, args.apprentice, reason=args.reason, on=optional_on(args)
    )


def _skills(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.record_skills(
        store,
        args.actor,
        args.apprentice,
        english_level=args.english_level,
        maths_level=args.maths_level,
        on=optional_on(args),
    )


def _list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = apprentices.list_apprentices(
        store,
        status=args.status,
        programme_ref=args.programme,
        mentor_ref=args.mentor,
        on=optional_on(args),
    )
    return {"apprentices": rows, "count": len(rows)}


def _show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.show_apprentice(store, args.apprentice, on=optional_on(args))


def _rotation_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.add_rotation(
        store,
        args.actor,
        args.apprentice,
        area=args.area,
        supervisor_ref=args.supervisor,
        starts_on=parse_date(args.starts_on),
        ends_on=parse_date(args.ends_on),
        objectives=args.objectives or "",
        on=optional_on(args),
    )


def _rotation_sign_off(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.sign_off_rotation(
        store,
        args.actor,
        args.rotation,
        notes=args.notes or "",
        on=optional_on(args),
    )


def _rotation_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.cancel_rotation(
        store, args.actor, args.rotation, reason=args.reason, on=optional_on(args)
    )


def _rotation_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = apprentices.list_rotations(
        store, apprentice_ref=args.apprentice, area=args.area, status=args.status
    )
    return {"rotations": rows, "count": len(rows)}


def _otj_log(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.log_otj(
        store,
        args.actor,
        args.apprentice,
        period_start=parse_date(args.period),
        contracted_hundredths=_hours_hundredths(args.contracted_hours),
        otj_hundredths=_hours_hundredths(args.otj_hours),
        notes=args.notes or "",
        on=optional_on(args),
    )


def _otj_amend(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.amend_otj(
        store,
        args.actor,
        args.apprentice,
        period_start=parse_date(args.period),
        contracted_hundredths=_hours_hundredths(args.contracted_hours),
        otj_hundredths=_hours_hundredths(args.otj_hours),
        reason=args.reason,
        on=optional_on(args),
    )


def _otj_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.list_otj(store, args.apprentice)


def _review_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.add_review(
        store,
        args.actor,
        args.apprentice,
        reviewer_ref=args.reviewer,
        progress_percent=args.progress,
        rag=args.rag,
        targets=args.targets or "",
        notes=args.notes or "",
        on=optional_on(args),
    )


def _review_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = apprentices.list_reviews(store, apprentice_ref=args.apprentice, rag=args.rag)
    return {"reviews": rows, "count": len(rows)}


def _funding_schedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.funding_schedule(store, args.apprentice, on=optional_on(args))


def _funding_claim(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.claim_funding(
        store,
        args.actor,
        args.apprentice,
        kind=args.kind or "monthly",
        period_start=parse_date(args.period) if args.period else None,
        on=optional_on(args),
    )


def _funding_pay(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.pay_funding(
        store,
        args.actor,
        args.claim,
        payment_ref=args.payment_ref,
        on=optional_on(args),
    )


def _funding_reverse(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.reverse_funding(
        store, args.actor, args.claim, reason=args.reason, on=optional_on(args)
    )


def _funding_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = apprentices.list_funding(
        store, apprentice_ref=args.apprentice, kind=args.kind, status=args.status
    )
    return {"funding_claims": rows, "count": len(rows)}


def _gateway_check(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.gateway_check(store, args.apprentice, on=optional_on(args))


def _gateway(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.enter_gateway(
        store, args.actor, args.apprentice, on=optional_on(args)
    )


def _epa_book(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.book_assessment(
        store,
        args.actor,
        args.apprentice,
        assessor_name=args.assessor,
        scheduled_on=parse_date(args.scheduled_on),
        assessor_org=args.assessor_org or "",
        on=optional_on(args),
    )


def _epa_result(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.record_assessment_result(
        store,
        args.actor,
        args.assessment,
        result=args.result,
        certificate_ref=args.certificate_ref or "",
        feedback=args.feedback or "",
        on=optional_on(args),
    )


def _epa_cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.cancel_assessment(
        store, args.actor, args.assessment, reason=args.reason, on=optional_on(args)
    )


def _epa_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    rows = apprentices.list_assessments(
        store, apprentice_ref=args.apprentice, status=args.status
    )
    return {"assessments": rows, "count": len(rows)}


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.due_list(
        store,
        on=optional_on(args),
        within_days=args.within_days if args.within_days is not None else 90,
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return apprentices.report(store, on=optional_on(args))


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser(
        "apprentice", help="engineering apprenticeships, funding and EPA"
    )
    sub = cmd.add_subparsers(dest="apprentice_command", required=True)

    rules_cmd = sub.add_parser("rules", help="show the apprenticeship rules")
    rules_cmd.set_defaults(handler=_rules)

    programme = sub.add_parser("programme-add", help="add a programme standard")
    programme.add_argument("--name", required=True)
    programme.add_argument("--level", type=int, required=True, help="2-5")
    programme.add_argument("--duration-months", type=int, required=True, help="12-60")
    programme.add_argument(
        "--funding-cap", required=True, help="funding band cap, e.g. 21000.00"
    )
    programme.add_argument("--standard-ref")
    programme.add_argument("--otj-percent", type=int, help="default 20")
    programme.add_argument("--review-weeks", type=int, help="default 12")
    programme.add_argument(
        "--completion-percent", type=int, help="withheld until completion"
    )
    programme.add_argument(
        "--required-areas",
        help="comma-separated: boiler_shop, machine_shop, carriage_wagon,"
        " permanent_way, signalling, electrical, fabrication",
    )
    programme.add_argument("--english-level", type=int, help="0-2, default 1")
    programme.add_argument("--maths-level", type=int, help="0-2, default 1")
    programme.add_argument("--max-epa-attempts", type=int, help="default 3")
    programme.add_argument("--notes")
    programme.add_argument("--on")
    programme.set_defaults(handler=_programme_add)

    retire = sub.add_parser("programme-retire", help="retire a programme")
    retire.add_argument("programme")
    retire.add_argument("--reason", required=True)
    retire.add_argument("--on")
    retire.set_defaults(handler=_programme_retire)

    plist = sub.add_parser("programme-list", help="list programmes")
    plist.add_argument("--status")
    plist.add_argument("--level", type=int)
    plist.set_defaults(handler=_programme_list)

    pshow = sub.add_parser("programme-show", help="show a programme")
    pshow.add_argument("programme")
    pshow.set_defaults(handler=_programme_show)

    apply_cmd = sub.add_parser("apply", help="record an application")
    apply_cmd.add_argument("--programme", required=True)
    apply_cmd.add_argument("--person", required=True, help="crew person code")
    apply_cmd.add_argument("--employer", required=True)
    apply_cmd.add_argument("--planned-start", required=True)
    apply_cmd.add_argument("--mentor", help="mentor person code")
    apply_cmd.add_argument("--prior-learning-months", type=int)
    apply_cmd.add_argument("--prior-learning-justification")
    apply_cmd.add_argument(
        "--co-investment-percent", type=int, help="employer share, default 5"
    )
    apply_cmd.add_argument(
        "--contracted-hours", help="contracted hours per week, default 37.5"
    )
    apply_cmd.add_argument("--notes")
    apply_cmd.add_argument("--on")
    apply_cmd.set_defaults(handler=_apply)

    mentor = sub.add_parser("assign-mentor", help="assign or change the mentor")
    mentor.add_argument("apprentice")
    mentor.add_argument("--mentor", required=True)
    mentor.add_argument("--on")
    mentor.set_defaults(handler=_assign_mentor)

    start = sub.add_parser("start", help="start the apprenticeship")
    start.add_argument("apprentice")
    start.add_argument("--on")
    start.set_defaults(handler=_start)

    break_start = sub.add_parser("break-start", help="start a break in learning")
    break_start.add_argument("apprentice")
    break_start.add_argument("--reason", required=True)
    break_start.add_argument("--expected-return", required=True)
    break_start.add_argument("--on")
    break_start.set_defaults(handler=_break_start)

    break_return = sub.add_parser("break-return", help="return from a break")
    break_return.add_argument("apprentice")
    break_return.add_argument("--notes")
    break_return.add_argument("--on")
    break_return.set_defaults(handler=_break_return)

    withdraw = sub.add_parser("withdraw", help="withdraw the apprentice")
    withdraw.add_argument("apprentice")
    withdraw.add_argument("--reason", required=True)
    withdraw.add_argument("--on")
    withdraw.set_defaults(handler=_withdraw)

    skills = sub.add_parser("skills-record", help="record English/maths levels")
    skills.add_argument("apprentice")
    skills.add_argument("--english-level", type=int)
    skills.add_argument("--maths-level", type=int)
    skills.add_argument("--on")
    skills.set_defaults(handler=_skills)

    listing = sub.add_parser("list", help="list apprentices")
    listing.add_argument("--status")
    listing.add_argument("--programme")
    listing.add_argument("--mentor")
    listing.add_argument("--on")
    listing.set_defaults(handler=_list)

    show = sub.add_parser("show", help="show an apprentice in full")
    show.add_argument("apprentice")
    show.add_argument("--on")
    show.set_defaults(handler=_show)

    rotation = sub.add_parser("rotation-add", help="plan a workshop rotation")
    rotation.add_argument("apprentice")
    rotation.add_argument(
        "--area",
        required=True,
        help="boiler_shop, machine_shop, carriage_wagon, permanent_way,"
        " signalling, electrical or fabrication",
    )
    rotation.add_argument("--supervisor", required=True, help="person code")
    rotation.add_argument("--starts-on", required=True)
    rotation.add_argument("--ends-on", required=True)
    rotation.add_argument("--objectives")
    rotation.add_argument("--on")
    rotation.set_defaults(handler=_rotation_add)

    sign_off = sub.add_parser(
        "rotation-sign-off", help="supervisor signs a rotation off"
    )
    sign_off.add_argument("rotation")
    sign_off.add_argument("--notes")
    sign_off.add_argument("--on")
    sign_off.set_defaults(handler=_rotation_sign_off)

    rcancel = sub.add_parser("rotation-cancel", help="cancel a planned rotation")
    rcancel.add_argument("rotation")
    rcancel.add_argument("--reason", required=True)
    rcancel.add_argument("--on")
    rcancel.set_defaults(handler=_rotation_cancel)

    rlist = sub.add_parser("rotation-list", help="list rotations")
    rlist.add_argument("--apprentice")
    rlist.add_argument("--area")
    rlist.add_argument("--status")
    rlist.set_defaults(handler=_rotation_list)

    otj = sub.add_parser("otj-log", help="log a month's off-the-job hours")
    otj.add_argument("apprentice")
    otj.add_argument("--period", required=True, help="first of month YYYY-MM-01")
    otj.add_argument("--contracted-hours", required=True)
    otj.add_argument("--otj-hours", required=True)
    otj.add_argument("--notes")
    otj.add_argument("--on")
    otj.set_defaults(handler=_otj_log)

    amend = sub.add_parser("otj-amend", help="correct a month's hours")
    amend.add_argument("apprentice")
    amend.add_argument("--period", required=True)
    amend.add_argument("--contracted-hours", required=True)
    amend.add_argument("--otj-hours", required=True)
    amend.add_argument("--reason", required=True)
    amend.add_argument("--on")
    amend.set_defaults(handler=_otj_amend)

    olist = sub.add_parser("otj-list", help="monthly hours and the summary")
    olist.add_argument("apprentice")
    olist.set_defaults(handler=_otj_list)

    review = sub.add_parser("review-add", help="record a progress review")
    review.add_argument("apprentice")
    review.add_argument("--reviewer", required=True, help="person code")
    review.add_argument("--progress", type=int, required=True, help="0-100")
    review.add_argument("--rag", required=True, help="on_track, at_risk or off_track")
    review.add_argument("--targets")
    review.add_argument("--notes")
    review.add_argument("--on")
    review.set_defaults(handler=_review_add)

    review_list = sub.add_parser("review-list", help="list progress reviews")
    review_list.add_argument("--apprentice")
    review_list.add_argument("--rag")
    review_list.set_defaults(handler=_review_list)

    schedule = sub.add_parser("funding-schedule", help="derived funding schedule")
    schedule.add_argument("apprentice")
    schedule.add_argument("--on")
    schedule.set_defaults(handler=_funding_schedule)

    claim = sub.add_parser("funding-claim", help="claim monthly/completion funding")
    claim.add_argument("apprentice")
    claim.add_argument("--kind", help="monthly (default) or completion")
    claim.add_argument("--period", help="first of month, for monthly claims")
    claim.add_argument("--on")
    claim.set_defaults(handler=_funding_claim)

    pay = sub.add_parser("funding-pay", help="mark a claim paid")
    pay.add_argument("claim")
    pay.add_argument("--payment-ref", required=True)
    pay.add_argument("--on")
    pay.set_defaults(handler=_funding_pay)

    reverse = sub.add_parser("funding-reverse", help="reverse a claim")
    reverse.add_argument("claim")
    reverse.add_argument("--reason", required=True)
    reverse.add_argument("--on")
    reverse.set_defaults(handler=_funding_reverse)

    flist = sub.add_parser("funding-list", help="list funding claims")
    flist.add_argument("--apprentice")
    flist.add_argument("--kind")
    flist.add_argument("--status")
    flist.set_defaults(handler=_funding_list)

    gateway_check = sub.add_parser(
        "gateway-check", help="may gateway be entered, and what blocks it?"
    )
    gateway_check.add_argument("apprentice")
    gateway_check.add_argument("--on")
    gateway_check.set_defaults(handler=_gateway_check)

    gateway = sub.add_parser("gateway", help="enter gateway")
    gateway.add_argument("apprentice")
    gateway.add_argument("--on")
    gateway.set_defaults(handler=_gateway)

    book = sub.add_parser("epa-book", help="book the end-point assessment")
    book.add_argument("apprentice")
    book.add_argument("--assessor", required=True, help="independent assessor")
    book.add_argument("--assessor-org")
    book.add_argument("--scheduled-on", required=True)
    book.add_argument("--on")
    book.set_defaults(handler=_epa_book)

    result = sub.add_parser("epa-result", help="record the EPA result")
    result.add_argument("assessment")
    result.add_argument(
        "--result", required=True, help="pass, merit, distinction or fail"
    )
    result.add_argument("--certificate-ref", help="required on a pass")
    result.add_argument("--feedback")
    result.add_argument("--on")
    result.set_defaults(handler=_epa_result)

    ecancel = sub.add_parser("epa-cancel", help="cancel an EPA booking")
    ecancel.add_argument("assessment")
    ecancel.add_argument("--reason", required=True)
    ecancel.add_argument("--on")
    ecancel.set_defaults(handler=_epa_cancel)

    elist = sub.add_parser("epa-list", help="list end-point assessments")
    elist.add_argument("--apprentice")
    elist.add_argument("--status")
    elist.set_defaults(handler=_epa_list)

    due = sub.add_parser("due", help="reviews, ends, breaks and claims due")
    due.add_argument("--within-days", type=int)
    due.add_argument("--on")
    due.set_defaults(handler=_due)

    report_cmd = sub.add_parser("report", help="cohort and funding totals")
    report_cmd.add_argument("--on")
    report_cmd.set_defaults(handler=_report)
