"""CLI handlers for training and competency assessment."""

from __future__ import annotations

import argparse
from typing import Any

from . import training
from .crew import ROLES
from .store import Store
from .values import parse_date, parse_time_minutes


def _on(args: argparse.Namespace) -> Any:
    return parse_date(args.on) if getattr(args, "on", None) else None


def _course_add(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "course": training.add_course(
            store,
            args.actor,
            code=args.code,
            title=args.title,
            kind=args.kind,
            role=args.role or "",
            prerequisite_role=args.prerequisite or "",
            validity_months=args.validity_months,
            duration_minutes=args.duration_minutes,
            capacity=args.capacity,
        )
    }


def _course_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"courses": training.list_courses(store)}


def _course_retire(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"course": training.retire_course(store, args.actor, args.ref)}


def _session_schedule(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "session": training.schedule_session(
            store,
            args.actor,
            course_ref=args.course,
            session_date=parse_date(args.date),
            start_min=parse_time_minutes(args.start),
            station_ref=args.station,
            instructor_ref=args.instructor,
            capacity=args.capacity,
        )
    }


def _session_list(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"sessions": training.list_sessions(store, status=args.status)}


def _session_show(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {"session": training.show_session(store, args.ref)}


def _enrol(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "session": training.enrol(
            store, args.actor, args.ref, person_ref=args.person, on=_on(args)
        )
    }


def _withdraw(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "session": training.withdraw(
            store, args.actor, args.ref, person_ref=args.person
        )
    }


def _assess(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "session": training.assess(
            store,
            args.actor,
            args.ref,
            person_ref=args.person,
            result=args.result,
            score=args.score,
            on=_on(args),
        )
    }


def _complete(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "session": training.complete_session(store, args.actor, args.ref, on=_on(args))
    }


def _cancel(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return {
        "session": training.cancel_session(
            store, args.actor, args.ref, reason=args.reason
        )
    }


def _due(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return training.training_due(
        store, on=parse_date(args.on), within_days=args.within_days
    )


def _report(store: Store, args: argparse.Namespace) -> dict[str, Any]:
    return training.training_report(
        store, from_date=parse_date(args.from_date), to_date=parse_date(args.to_date)
    )


def register(subparsers: argparse._SubParsersAction[Any]) -> None:
    cmd = subparsers.add_parser("training", help="training and competency assessment")
    sub = cmd.add_subparsers(dest="training_command", required=True)

    course = sub.add_parser("course", help="courses that grant competencies")
    course_sub = course.add_subparsers(dest="course_command", required=True)
    add = course_sub.add_parser("add", help="define a course")
    add.add_argument("code")
    add.add_argument("--title", required=True)
    add.add_argument("--kind", choices=training.COURSE_KINDS, required=True)
    add.add_argument("--role", choices=ROLES, help="competency granted")
    add.add_argument("--prerequisite", choices=ROLES)
    add.add_argument("--validity-months", type=int, default=24)
    add.add_argument("--duration-minutes", type=int, default=240)
    add.add_argument("--capacity", type=int, default=12)
    add.set_defaults(handler=_course_add)
    listing = course_sub.add_parser("list", help="list courses")
    listing.set_defaults(handler=_course_list)
    retire = course_sub.add_parser("retire", help="retire a course")
    retire.add_argument("ref")
    retire.set_defaults(handler=_course_retire)

    session = sub.add_parser("session", help="dated course sessions")
    session_sub = session.add_subparsers(dest="session_command", required=True)
    schedule = session_sub.add_parser("schedule", help="schedule a session")
    schedule.add_argument("--course", required=True)
    schedule.add_argument("--date", required=True)
    schedule.add_argument("--start", required=True, help="HH:MM")
    schedule.add_argument("--station", required=True)
    schedule.add_argument("--instructor", required=True, help="person code")
    schedule.add_argument("--capacity", type=int)
    schedule.set_defaults(handler=_session_schedule)
    sessions = session_sub.add_parser("list", help="list sessions")
    sessions.add_argument("--status", choices=training.SESSION_STATUSES)
    sessions.set_defaults(handler=_session_list)
    show = session_sub.add_parser("show", help="show one session")
    show.add_argument("ref")
    show.set_defaults(handler=_session_show)
    complete = session_sub.add_parser("complete", help="complete an assessed session")
    complete.add_argument("ref")
    complete.add_argument("--on")
    complete.set_defaults(handler=_complete)
    cancel = session_sub.add_parser("cancel", help="cancel a session")
    cancel.add_argument("ref")
    cancel.add_argument("--reason", required=True)
    cancel.set_defaults(handler=_cancel)

    enrol = sub.add_parser("enrol", help="enrol a person (waitlists when full)")
    enrol.add_argument("ref", help="session code")
    enrol.add_argument("--person", required=True)
    enrol.add_argument("--on")
    enrol.set_defaults(handler=_enrol)

    withdraw = sub.add_parser("withdraw", help="withdraw, promoting the waitlist")
    withdraw.add_argument("ref", help="session code")
    withdraw.add_argument("--person", required=True)
    withdraw.set_defaults(handler=_withdraw)

    assess = sub.add_parser("assess", help="record a result; a pass grants papers")
    assess.add_argument("ref", help="session code")
    assess.add_argument("--person", required=True)
    assess.add_argument("--result", choices=training.RESULTS, required=True)
    assess.add_argument("--score", type=int, help="0-100, pass is 70")
    assess.add_argument("--on")
    assess.set_defaults(handler=_assess)

    due = sub.add_parser("due", help="competencies expiring with no refresher booked")
    due.add_argument("--on", required=True)
    due.add_argument("--within-days", type=int, default=training.DUE_WINDOW_DAYS)
    due.set_defaults(handler=_due)

    report = sub.add_parser("report", help="sessions, pass rate and papers granted")
    report.add_argument("--from", dest="from_date", required=True)
    report.add_argument("--to", dest="to_date", required=True)
    report.set_defaults(handler=_report)
