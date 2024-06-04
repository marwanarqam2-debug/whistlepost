from datetime import date

import pytest
from conftest import ACTOR

from whistlepost import billing, crew, filming
from whistlepost.errors import ConflictError, NotFoundError, ValidationError
from whistlepost.store import Store

ON = date(2026, 6, 6)
SHOOT_DAY = date(2026, 8, 15)
FEE = 1_200_000  # $12,000
DEPOSIT = 300_000  # 25%


def setup_world(store: Store) -> None:
    crew.add_person(store, ACTOR, code="LOC01", name="Lou Locations")
    crew.add_person(store, ACTOR, code="OPS01", name="Ollie Operations")
    billing.add_customer(
        store, ACTOR, code="CUST1", name="Northlight Pictures", kind="organisation"
    )


def enquiry(store: Store, title: str = "The Last Signal", kind: str = "feature") -> str:
    view = filming.add_shoot(
        store,
        ACTOR,
        title=title,
        company="Northlight Pictures",
        kind=kind,
        customer_ref="CUST1",
        enquiry_on=ON,
    )
    return str(view["code"])


def recce_ok(store: Store, code: str, station: str = "ALP") -> None:
    filming.record_recce(
        store,
        ACTOR,
        code,
        station_ref=station,
        by_ref="LOC01",
        outcome="suitable",
        on=ON,
    )


def book_day(
    store: Store,
    code: str,
    *,
    station: str = "ALP",
    day: date = SHOOT_DAY,
    start: int = 360,
    end: int = 1080,
    exclusive: bool = True,
) -> str:
    filming.add_location(
        store,
        ACTOR,
        code,
        station_ref=station,
        on_date=day,
        start_min=start,
        end_min=end,
        exclusive=exclusive,
        on=ON,
    )
    return str(filming.show_shoot(store, code, on=ON)["locations"][-1]["code"])


def quoted(store: Store, code: str, fee: int = FEE) -> None:
    recce_ok(store, code)
    book_day(store, code)
    filming.quote(store, ACTOR, code, quote_cents=fee, on=ON)


def ready(store: Store, code: str, fee: int = FEE) -> None:
    """Quoted, paperwork done, deposit held: confirmable."""
    quoted(store, code, fee)
    filming.record_compliance(
        store,
        ACTOR,
        code,
        insurance_ref="PL-2026-441",
        risk_assessment_approved=True,
        on=ON,
    )
    filming.record_payment(
        store, ACTOR, code, kind="deposit", amount_cents=fee // 4, on=ON
    )


def confirmed(store: Store, code: str, fee: int = FEE) -> None:
    ready(store, code, fee)
    filming.confirm(store, ACTOR, code, on=ON)


def test_enquiry_rules(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    assert code == "FILM0001"
    view = filming.show_shoot(line_store, code, on=ON)
    assert view["status"] == "enquiry"
    assert view["customer"] == "CUST1"
    assert view["balance_cents"] is None
    assert "no suitable or conditional recce recorded" in view["readiness_reasons"]
    assert "not quoted yet" in view["readiness_reasons"]
    with pytest.raises(ValidationError, match="kind must be one of"):
        filming.add_shoot(
            line_store, ACTOR, title="X", company="Y", kind="advert", enquiry_on=ON
        )
    with pytest.raises(NotFoundError):
        filming.add_shoot(
            line_store,
            ACTOR,
            title="X",
            company="Y",
            kind="stills",
            customer_ref="NOPE",
            enquiry_on=ON,
        )
    with pytest.raises(NotFoundError):
        filming.show_shoot(line_store, "FILM9999", on=ON)
    # No customer is fine: the company name carries the enquiry.
    view = filming.add_shoot(
        line_store,
        ACTOR,
        title="Station Postcards",
        company="Solo Stills",
        kind="stills",
        enquiry_on=ON,
    )
    assert view["customer"] is None


def test_recce_gates_the_quote(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    book_day(line_store, code)
    with pytest.raises(ConflictError, match="quote after the recce"):
        filming.quote(line_store, ACTOR, code, quote_cents=FEE, on=ON)
    with pytest.raises(ValidationError, match="what the conditions are"):
        filming.record_recce(
            line_store,
            ACTOR,
            code,
            station_ref="ALP",
            by_ref="LOC01",
            outcome="conditional",
            on=ON,
        )
    view = filming.record_recce(
        line_store,
        ACTOR,
        code,
        station_ref="ALP",
        by_ref="LOC01",
        outcome="unsuitable",
        on=ON,
        note="platform too short for the crane",
    )
    assert view["status"] == "recce"
    with pytest.raises(ConflictError, match="nobody has walked"):
        filming.quote(line_store, ACTOR, code, quote_cents=FEE, on=ON)
    filming.record_recce(
        line_store,
        ACTOR,
        code,
        station_ref="BEX",
        by_ref="LOC01",
        outcome="conditional",
        on=ON,
        note="only if the loop is kept clear",
    )
    view = filming.quote(line_store, ACTOR, code, quote_cents=FEE, on=ON)
    assert view["status"] == "quoted"
    assert view["deposit_due_cents"] == DEPOSIT
    assert view["balance_cents"] == FEE


def test_quote_needs_a_day_and_rounds_the_deposit_up(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    recce_ok(line_store, code)
    with pytest.raises(ConflictError, match="no location day to price"):
        filming.quote(line_store, ACTOR, code, quote_cents=FEE, on=ON)
    book_day(line_store, code)
    view = filming.quote(
        line_store, ACTOR, code, quote_cents=100_001, deposit_percent=25, on=ON
    )
    assert view["deposit_due_cents"] == 25_001  # never a cent short
    # Re-quoting while quoted is allowed, under held money is not.
    filming.record_payment(
        line_store, ACTOR, code, kind="deposit", amount_cents=25_001, on=ON
    )
    with pytest.raises(ConflictError, match="refund first"):
        filming.quote(line_store, ACTOR, code, quote_cents=20_000, on=ON)


def test_location_days_and_dropping(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    first = book_day(line_store, code)
    with pytest.raises(ConflictError, match="one unit, one booking"):
        book_day(line_store, code, start=600, end=900, exclusive=False)
    # Back-to-back at the same station is a different booking.
    book_day(line_store, code, start=1080, end=1200, exclusive=False)
    with pytest.raises(ValidationError, match="ends after it starts"):
        book_day(line_store, code, station="BEX", start=900, end=900)
    view = filming.drop_location(line_store, ACTOR, first, on=ON)
    assert view["location_days"] == 1
    assert view["next_location"]["start"] == "18:00"
    with pytest.raises(NotFoundError):
        filming.drop_location(line_store, ACTOR, "FLOC9999", on=ON)


def test_requirements_must_be_decided(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    filming.add_requirement(
        line_store, ACTOR, code, kind="locomotive", detail="steam, in steam", on=ON
    )
    filming.add_requirement(line_store, ACTOR, code, kind="night_shoot", on=ON)
    with pytest.raises(ConflictError, match="already asks for locomotive"):
        filming.add_requirement(line_store, ACTOR, code, kind="locomotive", on=ON)
    reqs = filming.show_shoot(line_store, code, on=ON)["requirements"]
    by_kind = {r["kind"]: r["code"] for r in reqs}
    filming.decide_requirement(
        line_store, ACTOR, by_kind["locomotive"], status="agreed", on=ON
    )
    with pytest.raises(ConflictError, match="already agreed"):
        filming.decide_requirement(
            line_store, ACTOR, by_kind["locomotive"], status="declined", on=ON
        )
    ready(line_store, code)
    view = filming.show_shoot(line_store, code, on=ON)
    assert view["ready_to_confirm"] is False
    assert any("night_shoot" in r for r in view["readiness_reasons"])
    with pytest.raises(ConflictError, match="not ready to confirm"):
        filming.confirm(line_store, ACTOR, code, on=ON)
    filming.decide_requirement(
        line_store, ACTOR, by_kind["night_shoot"], status="declined", on=ON
    )
    view = filming.confirm(line_store, ACTOR, code, on=ON)
    assert view["status"] == "confirmed"
    assert view["agreed_cents"] == FEE
    with pytest.raises(ConflictError, match="requirements are settled"):
        filming.add_requirement(line_store, ACTOR, code, kind="parking", on=ON)


def test_confirmation_needs_paperwork_and_deposit(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    quoted(line_store, code)
    view = filming.show_shoot(line_store, code, on=ON)
    assert any("insurance" in r for r in view["readiness_reasons"])
    assert any("risk assessment" in r for r in view["readiness_reasons"])
    assert any("deposit short" in r for r in view["readiness_reasons"])
    filming.record_compliance(line_store, ACTOR, code, insurance_ref="PL-1", on=ON)
    filming.record_payment(
        line_store, ACTOR, code, kind="deposit", amount_cents=DEPOSIT - 1, on=ON
    )
    with pytest.raises(ConflictError, match="risk assessment not approved"):
        filming.confirm(line_store, ACTOR, code, on=ON)
    filming.record_compliance(
        line_store, ACTOR, code, risk_assessment_approved=True, on=ON
    )
    with pytest.raises(ConflictError, match="deposit short"):
        filming.confirm(line_store, ACTOR, code, on=ON)
    filming.record_payment(
        line_store, ACTOR, code, kind="deposit", amount_cents=1, on=ON
    )
    assert filming.show_shoot(line_store, code, on=ON)["ready_to_confirm"] is True
    filming.confirm(line_store, ACTOR, code, on=ON)


def rival(
    store: Store,
    title: str,
    *,
    exclusive: bool,
    station: str = "ALP",
    start: int = 600,
    end: int = 900,
) -> str:
    code = enquiry(store, title=title, kind="commercial")
    recce_ok(store, code, station)
    book_day(store, code, station=station, start=start, end=end, exclusive=exclusive)
    filming.quote(store, ACTOR, code, quote_cents=400_000, on=ON)
    filming.record_compliance(
        store,
        ACTOR,
        code,
        insurance_ref="PL-2",
        risk_assessment_approved=True,
        on=ON,
    )
    filming.record_payment(
        store, ACTOR, code, kind="deposit", amount_cents=100_000, on=ON
    )
    return code


def test_exclusive_days_clash_non_exclusive_share(line_store: Store):
    setup_world(line_store)
    first = enquiry(line_store)
    confirmed(line_store, first)  # ALP exclusive 06:00-18:00 on SHOOT_DAY
    # A non-exclusive unit still cannot share an exclusive day.
    second = rival(line_store, "Tea Advert", exclusive=False)
    with pytest.raises(ConflictError, match="clashes with FILM0001"):
        filming.confirm(line_store, ACTOR, second, on=ON)
    # Another station the same day is fine.
    filming.drop_location(
        line_store,
        ACTOR,
        filming.show_shoot(line_store, second, on=ON)["locations"][0]["code"],
        on=ON,
    )
    book_day(line_store, second, station="BEX", start=600, end=900, exclusive=True)
    filming.confirm(line_store, ACTOR, second, on=ON)
    # Two non-exclusive units may share a platform.
    third = rival(line_store, "Postcard Stills", exclusive=False, station="CIN")
    filming.confirm(line_store, ACTOR, third, on=ON)
    fourth = rival(line_store, "Music Promo", exclusive=False, station="CIN")
    filming.confirm(line_store, ACTOR, fourth, on=ON)
    # But an exclusive claim over their shared day is refused.
    fifth = rival(line_store, "Period Drama", exclusive=True, station="CIN")
    with pytest.raises(ConflictError, match="clashes with"):
        filming.confirm(line_store, ACTOR, fifth, on=ON)
    # A confirmed shoot adding a clashing day is refused at booking.
    with pytest.raises(ConflictError, match="clashes with FILM0001"):
        book_day(line_store, second, start=700, end=800, exclusive=False)


def test_payment_ledger_never_overpays(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    with pytest.raises(ConflictError, match="not quoted"):
        filming.record_payment(
            line_store, ACTOR, code, kind="deposit", amount_cents=1, on=ON
        )
    quoted(line_store, code)
    with pytest.raises(ConflictError, match="balance follows confirmation"):
        filming.record_payment(
            line_store, ACTOR, code, kind="balance", amount_cents=1, on=ON
        )
    filming.record_payment(
        line_store, ACTOR, code, kind="deposit", amount_cents=DEPOSIT, on=ON
    )
    with pytest.raises(ConflictError, match="would overpay"):
        filming.record_payment(
            line_store,
            ACTOR,
            code,
            kind="deposit",
            amount_cents=FEE - DEPOSIT + 1,
            on=ON,
        )
    with pytest.raises(ConflictError, match="cannot refund"):
        filming.record_payment(
            line_store,
            ACTOR,
            code,
            kind="refund",
            amount_cents=DEPOSIT + 1,
            on=ON,
        )
    view = filming.record_payment(
        line_store,
        ACTOR,
        code,
        kind="refund",
        amount_cents=50_000,
        on=ON,
        note="overpaid the deposit",
    )
    assert view["paid_cents"] == DEPOSIT - 50_000
    assert view["balance_cents"] == FEE - DEPOSIT + 50_000


def test_cancellation_fee_tiers(line_store: Store):
    setup_world(line_store)
    # Over thirty days out: the deposit only.
    early = enquiry(line_store, title="Early")
    confirmed(line_store, early)
    view = filming.cancel(line_store, ACTOR, early, on=date(2026, 7, 1))
    assert view["cancellation_fee_cents"] == DEPOSIT
    # The deposit held exactly settles it; the file closes.
    view = filming.close(line_store, ACTOR, early, on=date(2026, 7, 2))
    assert view["status"] == "closed"
    # Eight to thirty days: half the fee.
    mid = enquiry(line_store, title="Mid")
    book_day(line_store, mid, station="BEX")
    recce_ok(line_store, mid, "BEX")
    filming.quote(line_store, ACTOR, mid, quote_cents=FEE, on=ON)
    filming.record_compliance(
        line_store,
        ACTOR,
        mid,
        insurance_ref="PL-3",
        risk_assessment_approved=True,
        on=ON,
    )
    filming.record_payment(
        line_store, ACTOR, mid, kind="deposit", amount_cents=DEPOSIT, on=ON
    )
    filming.confirm(line_store, ACTOR, mid, on=ON)
    view = filming.show_shoot(line_store, mid, on=date(2026, 7, 20))
    assert view["cancellation_fee_if_today_cents"] == FEE // 2
    view = filming.cancel(line_store, ACTOR, mid, on=date(2026, 7, 20))
    assert view["cancellation_fee_cents"] == FEE // 2
    with pytest.raises(ConflictError, match="settle or refund"):
        filming.close(line_store, ACTOR, mid, on=date(2026, 7, 21))
    filming.record_payment(
        line_store, ACTOR, mid, kind="refund", amount_cents=DEPOSIT, on=ON
    )
    # Refunding everything overshoots the other way; fee still owed,
    # and only settling that fee (never a fresh deposit) is taken.
    with pytest.raises(ConflictError, match="settle or refund"):
        filming.close(line_store, ACTOR, mid, on=date(2026, 7, 21))
    with pytest.raises(ConflictError, match="only its cancellation"):
        filming.record_payment(
            line_store, ACTOR, mid, kind="deposit", amount_cents=1, on=ON
        )
    filming.record_payment(
        line_store, ACTOR, mid, kind="balance", amount_cents=FEE // 2, on=ON
    )
    filming.close(line_store, ACTOR, mid, on=date(2026, 7, 21))
    # A week or less: the whole fee.  Before confirmation: nothing.
    late = enquiry(line_store, title="Late")
    recce_ok(line_store, late, "CIN")
    book_day(line_store, late, station="CIN")
    filming.quote(line_store, ACTOR, late, quote_cents=FEE, on=ON)
    filming.record_compliance(
        line_store,
        ACTOR,
        late,
        insurance_ref="PL-4",
        risk_assessment_approved=True,
        on=ON,
    )
    filming.record_payment(
        line_store, ACTOR, late, kind="deposit", amount_cents=DEPOSIT, on=ON
    )
    filming.confirm(line_store, ACTOR, late, on=ON)
    view = filming.cancel(line_store, ACTOR, late, on=date(2026, 8, 10))
    assert view["cancellation_fee_cents"] == FEE
    unconfirmed = enquiry(line_store, title="Just Looking")
    view = filming.cancel(line_store, ACTOR, unconfirmed, on=ON)
    assert view["cancellation_fee_cents"] == 0
    filming.close(line_store, ACTOR, unconfirmed, on=ON)


def test_shoot_wrap_invoice_close(line_store: Store):
    setup_world(line_store)
    code = enquiry(line_store)
    confirmed(line_store, code)
    day_one = filming.show_shoot(line_store, code, on=ON)["locations"][0]["code"]
    book_day(line_store, code, station="BEX", day=date(2026, 8, 16))
    with pytest.raises(ConflictError, match="cameras roll then"):
        filming.start_shooting(line_store, ACTOR, code, on=date(2026, 8, 14))
    with pytest.raises(ConflictError, match="wrap reports belong"):
        filming.wrap_location(
            line_store,
            ACTOR,
            day_one,
            actual_start_min=390,
            actual_end_min=1050,
            on=SHOOT_DAY,
        )
    filming.start_shooting(line_store, ACTOR, code, on=SHOOT_DAY)
    with pytest.raises(ConflictError, match="unshot days ahead"):
        filming.wrap(line_store, ACTOR, code, on=SHOOT_DAY)
    filming.wrap_location(
        line_store,
        ACTOR,
        day_one,
        actual_start_min=390,
        actual_end_min=1050,
        note="rain cover used; one near miss with a trolley",
        on=SHOOT_DAY,
    )
    with pytest.raises(ConflictError, match="already has its wrap report"):
        filming.wrap_location(
            line_store,
            ACTOR,
            day_one,
            actual_start_min=390,
            actual_end_min=1050,
            on=SHOOT_DAY,
        )
    # The second day is now past, reported or not: the shoot wraps.
    view = filming.wrap(line_store, ACTOR, code, on=date(2026, 8, 17))
    assert view["status"] == "wrapped"
    view = filming.invoice(line_store, ACTOR, code, on=date(2026, 8, 18))
    assert view["balance_cents"] == FEE - DEPOSIT
    with pytest.raises(ConflictError, match="balance settles"):
        filming.close(line_store, ACTOR, code, on=date(2026, 8, 18))
    filming.record_payment(
        line_store,
        ACTOR,
        code,
        kind="balance",
        amount_cents=FEE - DEPOSIT,
        on=date(2026, 8, 20),
    )
    view = filming.close(line_store, ACTOR, code, on=date(2026, 8, 20))
    assert view["status"] == "closed"
    assert view["balance_cents"] == 0


def test_list_filters_and_report(line_store: Store):
    setup_world(line_store)
    first = enquiry(line_store)
    confirmed(line_store, first)
    second = enquiry(line_store, title="Tea Advert", kind="commercial")
    quoted(line_store, second, fee=400_000)
    third = enquiry(line_store, title="Postcards", kind="stills")
    assert [v["code"] for v in filming.list_shoots(line_store, on=ON)] == [
        first,
        second,
        third,
    ]
    assert [
        v["code"] for v in filming.list_shoots(line_store, status="quoted", on=ON)
    ] == [second]
    assert [
        v["code"] for v in filming.list_shoots(line_store, station_ref="ALP", on=ON)
    ] == [first, second]
    report = filming.report(line_store, on=ON)
    assert report["shoots"] == 3
    assert report["pipeline"] == {"confirmed": 1, "quoted": 1, "enquiry": 1}
    assert report["quoted_cents"] == 400_000
    assert report["confirmed_fees_cents"] == FEE
    assert report["deposits_held_cents"] == DEPOSIT
    assert [u["shoot"] for u in report["upcoming"]] == [first]
    assert report["station_utilisation"] == [
        {"station": "ALP", "days": 1, "exclusive_days": 1, "minutes": 720}
    ]
    show = filming.show_shoot(line_store, first, on=ON)
    assert show["locations"][0]["start"] == "06:00"
    assert show["recces"][0]["outcome"] == "suitable"
    assert show["payments"][0]["kind"] == "deposit"
