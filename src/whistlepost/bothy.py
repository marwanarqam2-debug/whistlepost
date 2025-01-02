"""Bothy: volunteer overnight accommodation in the bunk rooms.

A heritage line runs on people who travel in for a turn, and the
early turn starts before the first bus.  The bothy -- the bunk
room over the booking office, the converted van body by the shed --
is where those volunteers sleep the night before.  This module is
the warden's book: which rooms and beds exist, who has booked
which bed for which nights, whether the key deposit is in the
tin, and whether the room has been cleaned since the last guest
left.

A room has beds, but the fire limit is its own number and may be
smaller than the bed count: the third bunk does not make a third
sleeper legal.  A booking copies the room's key deposit, and nobody
checks in -- nobody gets the key -- until it is recorded as paid.
Checking out means the key comes back; any deduction says why, and
the rest is refunded on the spot.  A room somebody has checked out
of is dirty until a cleaning is recorded on or after that checkout,
and the next guest does not check in over the last one's sheets.

A booking may name the duty shift it serves.  When it does, the
volunteer must actually be signed up for that shift, and the shift
must fall on the night before, during, or the morning after the
stay -- the bothy is for working the line, not a cheap hotel.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from .crew import get_person
from .errors import ConflictError, NotFoundError, ValidationError
from .line import get_station
from .mutations import check_transition, require_actor
from .shifts import get_shift
from .store import Store, next_code, now_iso
from .store import get_record as _get
from .values import (
    format_money,
    normalize_code,
    require_choice,
    require_int_range,
    require_text,
)

Ref = str | int

ROOM_STATUSES = ("open", "closed")
ROOM_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("closed",),
    "closed": ("open",),
}
BED_KINDS = ("bunk_lower", "bunk_upper", "single", "double", "sofa_bed")
BED_STATUSES = ("in_service", "out_of_service")
BOOKING_STATUSES = ("booked", "checked_in", "checked_out", "cancelled", "no_show")
BOOKING_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "booked": ("checked_in", "cancelled", "no_show"),
    "checked_in": ("checked_out",),
    "checked_out": (),
    "cancelled": (),
    "no_show": (),
}
CLEANING_KINDS = ("turnaround", "deep")
MAX_STAY_NIGHTS, MAX_DEPOSIT_CENTS = 14, 100_000


def get_room(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "bothy_rooms", ref, "bothy room")


def get_booking(store: Store, ref: Ref) -> dict[str, Any]:
    return _get(store, "bothy_bookings", ref, "bothy booking")


def get_bed(store: Store, ref: Ref) -> dict[str, Any]:
    """A bed by id, or by ``ROOM/LABEL`` as the warden writes it."""
    row = None
    if isinstance(ref, str) and "/" in ref:
        room_code, _, label = ref.partition("/")
        room = get_room(store, room_code.strip())
        row = store.one(
            "SELECT * FROM bothy_beds WHERE room_id = ?" " AND UPPER(label) = UPPER(?)",
            (room["id"], label.strip()),
        )
    elif isinstance(ref, int) or str(ref).isdigit():
        row = store.one("SELECT * FROM bothy_beds WHERE id = ?", (int(ref),))
    if row is None:
        raise NotFoundError(f"no such bothy bed: {ref!r} (want an id or ROOM/LABEL)")
    return row


def _cleaning_state(store: Store, room_id: int) -> tuple[bool, str | None, str | None]:
    """(needs cleaning, last checkout, last cleaned) for one room.

    Dirtiness is derived, never stored: dirty when the latest checkout
    is later than the latest cleaning, so a cleaning dated before
    that checkout does not clear it."""
    checkout = store.one(
        "SELECT MAX(b.checked_out_on) AS d FROM bothy_bookings b"
        " JOIN bothy_beds bed ON bed.id = b.bed_id"
        " WHERE bed.room_id = ? AND b.status = 'checked_out'",
        (room_id,),
    )
    cleaned = store.one(
        "SELECT MAX(cleaned_on) AS d FROM bothy_cleanings WHERE room_id = ?", (room_id,)
    )
    last_out = checkout["d"] if checkout else None
    last_clean = cleaned["d"] if cleaned else None
    dirty = bool(last_out and (last_clean is None or last_clean < last_out))
    return dirty, last_out, last_clean


def _room_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    station = (
        get_station(store, int(row["station_id"]))
        if row["station_id"] is not None
        else None
    )
    beds = store.all("SELECT status FROM bothy_beds WHERE room_id = ?", (row["id"],))
    dirty, last_out, last_clean = _cleaning_state(store, int(row["id"]))
    return {
        "id": row["id"],
        "code": row["code"],
        "name": row["name"],
        "station": station["code"] if station else None,
        "max_occupants": row["max_occupants"],
        "status": row["status"],
        "deposit_cents": row["deposit_cents"],
        "beds": len(beds),
        "deposit": format_money(int(row["deposit_cents"])),
        "beds_in_service": sum(1 for b in beds if b["status"] == "in_service"),
        "needs_cleaning": dirty,
        "last_checkout_on": last_out,
        "last_cleaned_on": last_clean,
        "notes": row["notes"] or None,
    }


def _bed_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    room = get_room(store, int(row["room_id"]))
    return {
        "id": row["id"],
        "room": room["code"],
        "room_id": row["room_id"],
        "label": row["label"],
        "ref": f"{room['code']}/{row['label']}",
        "kind": row["kind"],
        "status": row["status"],
        "notes": row["notes"] or None,
    }


def _booking_view(store: Store, row: dict[str, Any]) -> dict[str, Any]:
    bed = get_bed(store, int(row["bed_id"]))
    room = get_room(store, int(bed["room_id"]))
    person = get_person(store, int(row["person_id"]))
    shift = get_shift(store, int(row["shift_id"])) if row["shift_id"] else None
    nights = (
        date.fromisoformat(str(row["check_out_on"]))
        - date.fromisoformat(str(row["check_in_on"]))
    ).days
    refund = (
        int(row["deposit_cents"]) - int(row["deduction_cents"])
        if row["deposit_refunded_on"] is not None
        else None
    )
    return {
        "id": row["id"],
        "code": row["code"],
        "room": room["code"],
        "bed": f"{room['code']}/{bed['label']}",
        "bed_id": row["bed_id"],
        "person": person["code"],
        "person_name": person["name"],
        "shift": shift["code"] if shift else None,
        "nights": nights,
        "check_in_on": row["check_in_on"],
        "check_out_on": row["check_out_on"],
        "status": row["status"],
        "deposit_cents": row["deposit_cents"],
        "deposit_paid_on": row["deposit_paid_on"],
        "deposit_refunded_on": row["deposit_refunded_on"],
        "deduction_cents": row["deduction_cents"],
        "deduction_reason": row["deduction_reason"] or None,
        "refund_cents": refund,
        "key_issued_on": row["key_issued_on"],
        "key_returned_on": row["key_returned_on"],
        "notes": row["notes"] or None,
        "checked_in_on": row["checked_in_on"],
        "checked_out_on": row["checked_out_on"],
    }


def add_room(
    store: Store,
    actor: str | None,
    *,
    code: str,
    name: str,
    max_occupants: int,
    station_ref: Ref | None = None,
    deposit_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    code = normalize_code(code, what="bothy room code")
    name = require_text(name, what="room name", max_len=120)
    require_int_range(max_occupants, what="max occupants", low=1, high=50)
    require_int_range(deposit_cents, what="key deposit", low=0, high=MAX_DEPOSIT_CENTS)
    with store.write():
        if store.one("SELECT id FROM bothy_rooms WHERE code = ?", (code,)):
            raise ConflictError(f"bothy room code {code} already exists")
        station = get_station(store, station_ref) if station_ref else None
        room_id = store.execute(
            "INSERT INTO bothy_rooms (code, name, station_id, max_occupants,"
            " deposit_cents, notes, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                name,
                station["id"] if station else None,
                max_occupants,
                deposit_cents,
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(actor, "bothy.room_add", "bothy_room", room_id, {"code": code})
        return _room_view(store, get_room(store, room_id))


def list_rooms(
    store: Store,
    *,
    station_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, ROOM_STATUSES, "status")
    rows = store.all("SELECT * FROM bothy_rooms ORDER BY code")
    if station_ref is not None:
        station = get_station(store, station_ref)
        rows = [r for r in rows if r["station_id"] == station["id"]]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_room_view(store, r) for r in rows]


def show_room(store: Store, ref: Ref) -> dict[str, Any]:
    row = get_room(store, ref)
    view = _room_view(store, row)
    view["bed_list"] = [
        _bed_view(store, b)
        for b in store.all(
            "SELECT * FROM bothy_beds WHERE room_id = ? ORDER BY label", (row["id"],)
        )
    ]
    view["cleanings"] = [
        {
            "cleaned_on": c["cleaned_on"],
            "cleaner": c["cleaner"],
            "kind": c["kind"],
            "notes": c["notes"] or None,
        }
        for c in store.all(
            "SELECT * FROM bothy_cleanings WHERE room_id = ?"
            " ORDER BY cleaned_on, id",
            (row["id"],),
        )
    ]
    return view


def set_room_status(
    store: Store, actor: str | None, ref: Ref, *, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    with store.write():
        row = get_room(store, ref)
        check_transition("bothy room", str(row["status"]), status, ROOM_TRANSITIONS)
        if status == "closed":
            in_house = store.one(
                "SELECT COUNT(*) AS n FROM bothy_bookings b"
                " JOIN bothy_beds bed ON bed.id = b.bed_id"
                " WHERE bed.room_id = ? AND b.status = 'checked_in'",
                (row["id"],),
            )
            if in_house and int(in_house["n"]):
                raise ConflictError(
                    f"room {row['code']} has a guest checked in;"
                    " it does not close over them"
                )
        store.execute(
            "UPDATE bothy_rooms SET status = ? WHERE id = ?", (status, row["id"])
        )
        store.audit(
            actor,
            f"bothy.room_{status}",
            "bothy_room",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _room_view(store, get_room(store, int(row["id"])))


def add_bed(
    store: Store,
    actor: str | None,
    room_ref: Ref,
    *,
    label: str,
    kind: str,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    label = require_text(label, what="bed label", max_len=30)
    require_choice(kind, BED_KINDS, "bed kind")
    with store.write():
        room = get_room(store, room_ref)
        if store.one(
            "SELECT id FROM bothy_beds WHERE room_id = ?"
            " AND UPPER(label) = UPPER(?)",
            (room["id"], label),
        ):
            raise ConflictError(f"room {room['code']} already has a bed {label}")
        bed_id = store.execute(
            "INSERT INTO bothy_beds (room_id, label, kind, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (room["id"], label, kind, notes.strip(), now_iso()),
        )
        store.audit(
            actor,
            "bothy.bed_add",
            "bothy_bed",
            bed_id,
            {"room": room["code"], "label": label, "kind": kind},
        )
        return _bed_view(store, get_bed(store, bed_id))


def list_beds(
    store: Store,
    *,
    room_ref: Ref | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, BED_STATUSES, "status")
    rows = store.all(
        "SELECT bed.* FROM bothy_beds bed JOIN bothy_rooms room"
        " ON room.id = bed.room_id ORDER BY room.code, bed.label"
    )
    if room_ref is not None:
        room = get_room(store, room_ref)
        rows = [r for r in rows if r["room_id"] == room["id"]]
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    return [_bed_view(store, r) for r in rows]


def set_bed_status(
    store: Store, actor: str | None, ref: Ref, *, status: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    require_choice(status, BED_STATUSES, "bed status")
    with store.write():
        bed = get_bed(store, ref)
        if bed["status"] == status:
            raise ConflictError(f"bed {bed['label']} is already {status}")
        if status == "out_of_service":
            in_house = store.one(
                "SELECT code FROM bothy_bookings WHERE bed_id = ?"
                " AND status = 'checked_in'",
                (bed["id"],),
            )
            if in_house:
                raise ConflictError(
                    f"booking {in_house['code']} is checked in to that bed;"
                    " it is not taken out of service under them"
                )
        store.execute(
            "UPDATE bothy_beds SET status = ? WHERE id = ?", (status, bed["id"])
        )
        store.audit(
            actor,
            "bothy.bed_status",
            "bothy_bed",
            int(bed["id"]),
            {"label": bed["label"], "status": status},
        )
        return _bed_view(store, get_bed(store, int(bed["id"])))


def _overlapping(
    store: Store, *, where: str, key: int, start: date, end: date
) -> list[dict[str, Any]]:
    return store.all(
        f"SELECT * FROM bothy_bookings WHERE {where} = ?"  # noqa: S608
        " AND status IN ('booked', 'checked_in')"
        " AND check_in_on < ? AND check_out_on > ? ORDER BY check_in_on, id",
        (key, end.isoformat(), start.isoformat()),
    )


def _check_shift_tie(
    store: Store,
    person: dict[str, Any],
    shift: dict[str, Any],
    check_in_on: date,
    check_out_on: date,
) -> None:
    signup = store.one(
        "SELECT status FROM shift_signups WHERE shift_id = ? AND person_id = ?",
        (shift["id"], person["id"]),
    )
    if signup is None or signup["status"] not in ("signed_up", "completed"):
        raise ConflictError(
            f"{person['code']} is not signed up for shift {shift['code']};"
            " a bothy night tied to a turn needs the turn"
        )
    shift_day = date.fromisoformat(str(shift["shift_date"]))
    if not check_in_on - timedelta(days=1) <= shift_day <= check_out_on:
        raise ValidationError(
            f"shift {shift['code']} is on {shift['shift_date']}, outside the"
            f" stay {check_in_on.isoformat()} to {check_out_on.isoformat()}"
            " (the night before through the morning after)"
        )


def book(
    store: Store,
    actor: str | None,
    *,
    bed_ref: Ref,
    person_ref: Ref,
    check_in_on: date,
    check_out_on: date,
    shift_ref: Ref | None = None,
    notes: str = "",
) -> dict[str, Any]:
    actor = require_actor(actor)
    nights = (check_out_on - check_in_on).days
    if nights <= 0:
        raise ValidationError("check-out must be after check-in")
    if nights > MAX_STAY_NIGHTS:
        raise ValidationError(
            f"a bothy stay is at most {MAX_STAY_NIGHTS} nights, not {nights}"
        )
    with store.write():
        bed = get_bed(store, bed_ref)
        room = get_room(store, int(bed["room_id"]))
        person = get_person(store, person_ref)
        if room["status"] != "open":
            raise ConflictError(f"room {room['code']} is closed; it takes no bookings")
        if bed["status"] != "in_service":
            raise ConflictError(f"bed {room['code']}/{bed['label']} is out of service")
        if person["status"] != "active":
            raise ConflictError(
                f"{person['code']} is {person['status']}, not active;"
                " the bothy is for working volunteers"
            )
        shift = get_shift(store, shift_ref) if shift_ref is not None else None
        if shift is not None:
            _check_shift_tie(store, person, shift, check_in_on, check_out_on)
        clash = _overlapping(
            store,
            where="bed_id",
            key=int(bed["id"]),
            start=check_in_on,
            end=check_out_on,
        )
        if clash:
            raise ConflictError(
                f"bed {room['code']}/{bed['label']} is already booked"
                f" ({clash[0]['code']}, {clash[0]['check_in_on']}"
                f" to {clash[0]['check_out_on']})"
            )
        clash = _overlapping(
            store,
            where="person_id",
            key=int(person["id"]),
            start=check_in_on,
            end=check_out_on,
        )
        if clash:
            raise ConflictError(
                f"{person['code']} already holds booking {clash[0]['code']}"
                f" over those nights ({clash[0]['check_in_on']}"
                f" to {clash[0]['check_out_on']})"
            )
        room_bookings = store.all(
            "SELECT b.check_in_on, b.check_out_on FROM bothy_bookings b"
            " JOIN bothy_beds bed ON bed.id = b.bed_id"
            " WHERE bed.room_id = ? AND b.status IN ('booked', 'checked_in')"
            " AND b.check_in_on < ? AND b.check_out_on > ?",
            (room["id"], check_out_on.isoformat(), check_in_on.isoformat()),
        )
        for offset in range(nights):
            night = (check_in_on + timedelta(days=offset)).isoformat()
            in_room = sum(
                1
                for b in room_bookings
                if str(b["check_in_on"]) <= night < str(b["check_out_on"])
            )
            if in_room + 1 > int(room["max_occupants"]):
                raise ConflictError(
                    f"room {room['code']} sleeps {room['max_occupants']}"
                    f" by its fire limit and is full on {night}"
                )
        code = next_code(store, "bothy_bookings", "BTH")
        booking_id = store.execute(
            "INSERT INTO bothy_bookings (code, bed_id, person_id, shift_id,"
            " check_in_on, check_out_on, deposit_cents, notes, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                code,
                bed["id"],
                person["id"],
                shift["id"] if shift else None,
                check_in_on.isoformat(),
                check_out_on.isoformat(),
                room["deposit_cents"],
                notes.strip(),
                now_iso(),
            ),
        )
        store.audit(
            actor,
            "bothy.book",
            "bothy_booking",
            booking_id,
            {"code": code, "person": person["code"], "room": room["code"]},
        )
        return _booking_view(store, get_booking(store, booking_id))


def list_bookings(
    store: Store,
    *,
    status: str | None = None,
    person_ref: Ref | None = None,
    room_ref: Ref | None = None,
    from_date: date | None = None,
    to_date: date | None = None,
) -> list[dict[str, Any]]:
    if status is not None:
        require_choice(status, BOOKING_STATUSES, "status")
    if from_date is not None and to_date is not None and to_date < from_date:
        raise ValidationError("booking list end is before its start")
    rows = store.all("SELECT * FROM bothy_bookings ORDER BY check_in_on, id")
    if status is not None:
        rows = [r for r in rows if r["status"] == status]
    if person_ref is not None:
        person = get_person(store, person_ref)
        rows = [r for r in rows if r["person_id"] == person["id"]]
    if room_ref is not None:
        room = get_room(store, room_ref)
        bed_ids = {
            int(b["id"])
            for b in store.all(
                "SELECT id FROM bothy_beds WHERE room_id = ?", (room["id"],)
            )
        }
        rows = [r for r in rows if int(r["bed_id"]) in bed_ids]
    if from_date is not None:
        rows = [r for r in rows if str(r["check_out_on"]) > from_date.isoformat()]
    if to_date is not None:
        rows = [r for r in rows if str(r["check_in_on"]) <= to_date.isoformat()]
    return [_booking_view(store, r) for r in rows]


def show_booking(store: Store, ref: Ref) -> dict[str, Any]:
    return _booking_view(store, get_booking(store, ref))


def record_deposit(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        if row["status"] != "booked":
            raise ConflictError(
                f"booking {row['code']} is {row['status']};"
                " a deposit is recorded against a live booking"
            )
        if int(row["deposit_cents"]) == 0:
            raise ConflictError(f"booking {row['code']} has no key deposit to pay")
        if row["deposit_paid_on"] is not None:
            raise ConflictError(
                f"booking {row['code']} deposit was already paid"
                f" on {row['deposit_paid_on']}"
            )
        store.execute(
            "UPDATE bothy_bookings SET deposit_paid_on = ? WHERE id = ?",
            (on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "bothy.deposit",
            "bothy_booking",
            int(row["id"]),
            {"code": row["code"], "deposit_cents": row["deposit_cents"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])))


def check_in(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "bothy booking", str(row["status"]), "checked_in", BOOKING_TRANSITIONS
        )
        if not str(row["check_in_on"]) <= on.isoformat() < str(row["check_out_on"]):
            raise ConflictError(
                f"booking {row['code']} runs {row['check_in_on']}"
                f" to {row['check_out_on']}; {on.isoformat()} is outside it"
            )
        if int(row["deposit_cents"]) > 0 and row["deposit_paid_on"] is None:
            raise ConflictError(
                f"booking {row['code']} key deposit of"
                f" {format_money(int(row['deposit_cents']))} is unpaid;"
                " no deposit, no key"
            )
        bed = get_bed(store, int(row["bed_id"]))
        room = get_room(store, int(bed["room_id"]))
        if room["status"] != "open":
            raise ConflictError(f"room {room['code']} is closed")
        if bed["status"] != "in_service":
            raise ConflictError(f"bed {room['code']}/{bed['label']} is out of service")
        dirty, last_out, _ = _cleaning_state(store, int(room["id"]))
        if dirty:
            raise ConflictError(
                f"room {room['code']} has not been cleaned since the"
                f" checkout on {last_out}; nobody checks in over the last guest"
            )
        store.execute(
            "UPDATE bothy_bookings SET status = 'checked_in',"
            " checked_in_on = ?, key_issued_on = ? WHERE id = ?",
            (on.isoformat(), on.isoformat(), row["id"]),
        )
        store.audit(
            actor,
            "bothy.check_in",
            "bothy_booking",
            int(row["id"]),
            {"code": row["code"], "room": room["code"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])))


def check_out(
    store: Store,
    actor: str | None,
    ref: Ref,
    *,
    key_returned: bool,
    deduction_cents: int = 0,
    deduction_reason: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    require_int_range(
        deduction_cents, what="deposit deduction", low=0, high=MAX_DEPOSIT_CENTS
    )
    if deduction_cents > 0 and not deduction_reason.strip():
        raise ValidationError("a deduction from the deposit says why")
    if deduction_cents == 0 and deduction_reason.strip():
        raise ValidationError("a deduction reason with no deduction is a muddle")
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "bothy booking", str(row["status"]), "checked_out", BOOKING_TRANSITIONS
        )
        if deduction_cents > int(row["deposit_cents"]):
            raise ValidationError(
                f"deduction of {format_money(deduction_cents)} is more than"
                f" the {format_money(int(row['deposit_cents']))} deposit held"
            )
        if not key_returned:
            raise ConflictError(
                f"booking {row['code']} key has not come back;"
                " checkout waits for the key"
            )
        if on.isoformat() < str(row["checked_in_on"]):
            raise ValidationError("check-out is before the guest checked in")
        refunded_on = on.isoformat() if row["deposit_paid_on"] else None
        store.execute(
            "UPDATE bothy_bookings SET status = 'checked_out',"
            " checked_out_on = ?, key_returned_on = ?, deduction_cents = ?,"
            " deduction_reason = ?, deposit_refunded_on = ? WHERE id = ?",
            (
                on.isoformat(),
                on.isoformat(),
                deduction_cents,
                deduction_reason.strip(),
                refunded_on,
                row["id"],
            ),
        )
        store.audit(
            actor,
            "bothy.check_out",
            "bothy_booking",
            int(row["id"]),
            {
                "code": row["code"],
                "deduction_cents": deduction_cents,
                "refund_cents": (
                    int(row["deposit_cents"]) - deduction_cents if refunded_on else 0
                ),
            },
        )
        return _booking_view(store, get_booking(store, int(row["id"])))


def cancel_booking(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "bothy booking", str(row["status"]), "cancelled", BOOKING_TRANSITIONS
        )
        refunded_on = on.isoformat() if row["deposit_paid_on"] else None
        store.execute(
            "UPDATE bothy_bookings SET status = 'cancelled',"
            " deposit_refunded_on = ? WHERE id = ?",
            (refunded_on, row["id"]),
        )
        store.audit(
            actor,
            "bothy.cancel",
            "bothy_booking",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])))


def mark_no_show(
    store: Store, actor: str | None, ref: Ref, *, on: date | None = None
) -> dict[str, Any]:
    actor = require_actor(actor)
    on = on or date.today()
    with store.write():
        row = get_booking(store, ref)
        check_transition(
            "bothy booking", str(row["status"]), "no_show", BOOKING_TRANSITIONS
        )
        if on.isoformat() < str(row["check_in_on"]):
            raise ConflictError(
                f"booking {row['code']} does not start until"
                f" {row['check_in_on']}; the guest is not a no-show yet"
            )
        store.execute(
            "UPDATE bothy_bookings SET status = 'no_show'" " WHERE id = ?", (row["id"],)
        )
        store.audit(
            actor,
            "bothy.no_show",
            "bothy_booking",
            int(row["id"]),
            {"code": row["code"]},
        )
        return _booking_view(store, get_booking(store, int(row["id"])))


def record_cleaning(
    store: Store,
    actor: str | None,
    room_ref: Ref,
    *,
    cleaner: str,
    kind: str = "turnaround",
    notes: str = "",
    on: date | None = None,
) -> dict[str, Any]:
    actor = require_actor(actor)
    cleaner = require_text(cleaner, what="cleaner", max_len=80)
    require_choice(kind, CLEANING_KINDS, "cleaning kind")
    on = on or date.today()
    with store.write():
        room = get_room(store, room_ref)
        cleaning_id = store.execute(
            "INSERT INTO bothy_cleanings (room_id, cleaned_on, cleaner,"
            " kind, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (room["id"], on.isoformat(), cleaner, kind, notes.strip(), now_iso()),
        )
        store.audit(
            actor,
            "bothy.clean",
            "bothy_room",
            int(room["id"]),
            {"code": room["code"], "kind": kind, "cleaner": cleaner},
        )
        view = _room_view(store, get_room(store, int(room["id"])))
        view.update(
            {
                "cleaning_id": cleaning_id,
                "cleaned_on": on.isoformat(),
                "cleaner": cleaner,
                "cleaning_kind": kind,
            }
        )
        return view


def occupancy(
    store: Store, *, on: date | None = None, room_ref: Ref | None = None
) -> dict[str, Any]:
    """Who is in, and who is expected, on one night, room by room."""
    on = on or date.today()
    rooms = list_rooms(store)
    if room_ref is not None:
        room = get_room(store, room_ref)
        rooms = [r for r in rooms if r["id"] == room["id"]]
    covering = [
        _booking_view(store, r)
        for r in store.all(
            "SELECT * FROM bothy_bookings WHERE status IN ('booked', 'checked_in')"
            " AND check_in_on <= ? AND check_out_on > ? ORDER BY check_in_on, id",
            (on.isoformat(), on.isoformat()),
        )
    ]
    room_rows = []
    for room in rooms:
        guests = [g for g in covering if g["room"] == room["code"]]
        room_rows.append(
            {
                "room": room["code"],
                "name": room["name"],
                "status": room["status"],
                "max_occupants": room["max_occupants"],
                "needs_cleaning": room["needs_cleaning"],
                "in_house": sum(1 for g in guests if g["status"] == "checked_in"),
                "expected": sum(1 for g in guests if g["status"] == "booked"),
                "guests": guests,
            }
        )
    return {
        "on": on.isoformat(),
        "rooms": room_rows,
        "total_in_house": sum(int(r["in_house"]) for r in room_rows),
        "total_expected": sum(int(r["expected"]) for r in room_rows),
    }


def bothy_report(store: Store, *, from_date: date, to_date: date) -> dict[str, Any]:
    if to_date < from_date:
        raise ValidationError("report end is before its start")
    period_days = (to_date - from_date).days + 1
    bookings = store.all("SELECT * FROM bothy_bookings ORDER BY check_in_on, id")
    bed_room = {
        int(b["id"]): int(b["room_id"])
        for b in store.all("SELECT id, room_id FROM bothy_beds")
    }
    nights_stayed = 0
    room_nights: dict[int, int] = {}
    for row in bookings:
        if row["status"] not in ("checked_in", "checked_out"):
            continue
        start = max(date.fromisoformat(str(row["check_in_on"])), from_date)
        end = min(
            date.fromisoformat(str(row["check_out_on"])), to_date + timedelta(days=1)
        )
        stayed = max((end - start).days, 0)
        nights_stayed += stayed
        room_id = bed_room.get(int(row["bed_id"]))
        if room_id is not None:
            room_nights[room_id] = room_nights.get(room_id, 0) + stayed
    lo, hi = from_date.isoformat(), to_date.isoformat()
    held = sum(
        int(b["deposit_cents"])
        for b in bookings
        if b["deposit_paid_on"] and not b["deposit_refunded_on"]
    )
    refunded = sum(
        int(b["deposit_cents"]) - int(b["deduction_cents"])
        for b in bookings
        if b["deposit_refunded_on"] and lo <= str(b["deposit_refunded_on"]) <= hi
    )
    deducted = sum(
        int(b["deduction_cents"])
        for b in bookings
        if b["checked_out_on"] and lo <= str(b["checked_out_on"]) <= hi
    )
    cleanings = store.one(
        "SELECT COUNT(*) AS n FROM bothy_cleanings" " WHERE cleaned_on BETWEEN ? AND ?",
        (lo, hi),
    )
    rooms = list_rooms(store)
    occupancy_rows = []
    for room in rooms:
        capacity = int(room["max_occupants"]) * period_days
        used = room_nights.get(int(room["id"]), 0)
        occupancy_rows.append(
            {
                "room": room["code"],
                "nights_stayed": used,
                "capacity_nights": capacity,
                "occupancy_percent": (
                    round(100.0 * used / capacity, 1) if capacity else 0.0
                ),
            }
        )
    in_period = [b for b in bookings if lo <= str(b["check_in_on"]) <= hi]
    return {
        "from": lo,
        "to": hi,
        "rooms": len(rooms),
        "bookings": len(in_period),
        "nights_stayed": nights_stayed,
        "no_shows": sum(1 for b in in_period if b["status"] == "no_show"),
        "cancellations": sum(1 for b in in_period if b["status"] == "cancelled"),
        "deposits_held_cents": held,
        "deposits_refunded_cents": refunded,
        "deductions_cents": deducted,
        "cleanings": int(cleanings["n"]) if cleanings else 0,
        "rooms_needing_cleaning": [r["code"] for r in rooms if r["needs_cleaning"]],
        "occupancy": occupancy_rows,
    }
