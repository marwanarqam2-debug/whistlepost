"""Board pack: derived sections, previous period and attention flags."""

from __future__ import annotations

from datetime import date

import pytest

from whistlepost import boardpack
from whistlepost.errors import ValidationError
from whistlepost.store import Store

NOW = "2026-06-01T09:00:00"
JUNE = (date(2026, 6, 1), date(2026, 6, 30))


def seed(store: Store) -> None:
    """A small June with a smaller May behind it, across departments."""
    c = store.conn
    c.execute(
        "INSERT INTO stations (id, code, name, milepost_m, platforms,"
        " has_loop, has_water, has_coal, opened_year, status,"
        " platform_length_m, created_at)"
        " VALUES (1, 'ALP', 'Alport', 0, 2, 1, 1, 1, 1874, 'open', 90, ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO stations (id, code, name, milepost_m, platforms,"
        " has_loop, has_water, has_coal, opened_year, status,"
        " platform_length_m, created_at)"
        " VALUES (2, 'CIN', 'Cinderford', 11800, 1, 0, 0, 0, 1874,"
        " 'open', 90, ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO locomotives (id, number, name, kind,"
        " wheel_arrangement, built_year, weight_kg, max_trailing_kg,"
        " max_speed_kmh, tractive_effort_deci_kn, boiler_cert_expires,"
        " exam_due, home_station_id, status, created_at, length_m) VALUES"
        " (1, '5521', 'Alport', 'steam', '2-6-2', 1927, 60000, 300000,"
        " 40, 900, '2026-08-15', '2026-07-20', 1, 'operational', ?, 12)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO formations (id, code, purpose, locomotive_id,"
        " status, created_at) VALUES (1, 'F1', 'passenger', 1,"
        " 'ready', ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO fares (id, code, name, category, journey,"
        " price_cents, group_min, status, created_at) VALUES"
        " (1, 'STD', 'Standard', 'adult', 'return', 1200, 1, 'active', ?)",
        (NOW,),
    )
    # June: three services (ran late, ran, cancelled), one unrecorded.
    services = [
        (1, "2026-06-06", 600, 640),
        (2, "2026-06-13", 600, 640),
        (3, "2026-06-20", 600, 640),
        (4, "2026-06-27", 600, 640),
        (5, "2026-05-09", 600, 640),  # previous period
    ]
    for sid, day, dep, arr in services:
        c.execute(
            "INSERT INTO services (id, code, service_date, formation_id,"
            " from_station_id, to_station_id, depart_min, arrive_min,"
            " kind, status, created_at) VALUES (?, ?, ?, 1, 1, 2, ?, ?,"
            " 'timetabled', 'planned', ?)",
            (sid, f"S{sid}", day, dep, arr, NOW),
        )
    actuals = [
        (1, "ran", 605, 655),  # 15 late
        (2, "ran", 600, 642),  # within 5
        (3, "cancelled", None, None),
        (5, "ran", 600, 640),
    ]
    for sid, outcome, dep, arr in actuals:
        c.execute(
            "INSERT INTO service_actuals (service_id, outcome,"
            " actual_depart_min, actual_arrive_min, recorded_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (sid, outcome, dep, arr, NOW),
        )
    c.execute(
        "INSERT INTO delay_events (actual_id, minutes, cause_code,"
        " description, created_at) VALUES (1, 15, 'locomotive', 'steam', ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO bookings (reference, service_id, fare_id,"
        " customer_name, contact, party_size, unit_price_cents,"
        " total_cents, status, refund_cents, created_at) VALUES"
        " ('B1', 1, 1, 'Ada', 'a@x', 4, 1200, 4800, 'paid', 0, ?),"
        " ('B2', 2, 1, 'Ben', 'b@x', 2, 1200, 2400, 'paid', 600, ?),"
        " ('B3', 3, 1, 'Cid', 'c@x', 9, 1200, 10800, 'cancelled', 0, ?),"
        " ('B4', 5, 1, 'Dee', 'd@x', 2, 1200, 2400, 'paid', 0, ?)",
        (NOW, NOW, NOW, NOW),
    )
    c.execute(
        "INSERT INTO sales (code, station_id, sold_on, payment_method,"
        " subtotal_cents, discount_cents, total_cents, status, refunded_on, created_at)"
        " VALUES ('R1', 1, '2026-06-06', 'card', 3000, 300, 2700,"
        " 'completed', NULL, ?),"
        " ('R2', 1, '2026-06-07', 'cash', 1000, 0, 1000, 'refunded', '2026-06-08', ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO membership_types (id, code, name, price_cents,"
        " duration_months, max_people, status, created_at) VALUES"
        " (1, 'ADULT', 'Adult', 3000, 12, 1, 'active', ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO members (id, code, name, email, type_id, people,"
        " joined_on, expires_on, status, gift_aid, created_at) VALUES"
        " (1, 'M1', 'Ada', 'a@x', 1, 1, '2026-06-02', '2027-06-01',"
        " 'active', 1, ?),"
        " (2, 'M2', 'Ben', 'b@x', 1, 1, '2025-06-02', '2026-06-01',"
        " 'lapsed', 0, ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO member_payments (member_id, kind, amount_cents,"
        " period_from, period_to, on_date, created_at) VALUES"
        " (1, 'join', 3000, '2026-06-02', '2027-06-01', '2026-06-02', ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO donations (donor_name, amount_cents, purpose,"
        " gift_aid, on_date, created_at) VALUES"
        " ('Ada', 5000, 'boiler', 1, '2026-06-10', ?),"
        " ('Ben', 1000, 'general', 0, '2026-06-11', ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO customers (id, code, name, email, phone, kind,"
        " status, created_at) VALUES (1, 'C1', 'Film Co', 'f@x', '',"
        " 'organisation', 'active', ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO charters (code, customer_id, kind, station_id, hire_date,"
        " starts_min, ends_min, party_size, price_cents, deposit_cents,"
        " status, notes, cancelled_on, cancel_reason, cancellation_fee_cents,"
        " refund_due_cents, created_at) VALUES"
        " ('CH1', 1, 'station_event', 1, '2026-06-15', 540, 1020, 30, 90000, 20000,"
        " 'completed', '', NULL, '', 0, 0, ?),"
        " ('CH2', 1, 'station_event', 1, '2026-06-22', 540, 1020, 50, 70000, 0,"
        " 'cancelled', '', '2026-06-20', 'weather', 5000, 0, ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO invoices (id, code, customer_id, status, issued_on,"
        " due_on, void_reason, created_at) VALUES"
        " (1, 'INV1', 1, 'issued', '2026-06-03', '2026-06-17', '', ?),"
        " (2, 'INV2', 1, 'paid', '2026-06-04', '2026-06-18', '', ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO invoice_payments (invoice_id, amount_cents, method,"
        " reference, on_date, created_at) VALUES"
        " (2, 40000, 'bank', 'T1', '2026-06-09', ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO incidents (code, kind, severity, occurred_on,"
        " title, description, immediate_action, status, notifiable,"
        " notified_on, root_cause, closed_on, created_at) VALUES"
        " ('I1', 'near_miss', 'serious', '2026-06-06', 'Signal passed',"
        " 'd', 'stopped', 'investigating', 1, NULL, '', NULL, ?),"
        " ('I2', 'passenger_injury', 'minor', '2026-06-07', 'Slip', 'd', 'first aid',"
        " 'closed', 0, NULL, '', '2026-06-09', ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO defects (locomotive_id, title, severity, status, reported_on,"
        " reported_by, resolved_on, resolution, created_at) VALUES"
        " (1, 'Brake leak', 'safety', 'open', '2026-06-05', 'Ada', NULL,"
        " '', ?),"
        " (1, 'Paint chip', 'minor', 'resolved', '2026-05-20', 'Ben',"
        " '2026-06-08', 'touched up', ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO workshop_jobs (locomotive_id, title, kind, status, scheduled_on,"
        " completed_on, cost_cents, created_at) VALUES"
        " (1, 'Valve exam', 'exam', 'completed', '2026-06-01',"
        " '2026-06-08', 25000, ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO people (id, code, name, kind, status, joined_on,"
        " max_weekly_minutes, created_at) VALUES"
        " (1, 'P1', 'Ada', 'volunteer', 'active', '2020-01-01', 2400, ?),"
        " (2, 'P2', 'Ben', 'volunteer', 'active', '2020-01-01', 2400, ?)",
        (NOW, NOW),
    )
    c.execute(
        "INSERT INTO duty_shifts (id, code, station_id, role, shift_date,"
        " start_min, end_min, needed_count, status, notes, created_at)"
        " VALUES (1, 'D1', 1, 'station_host', '2026-06-06', 540, 1020, 3,"
        " 'open', '', ?)",
        (NOW,),
    )
    c.execute(
        "INSERT INTO shift_signups (shift_id, person_id, status,"
        " created_at) VALUES (1, 1, 'completed', ?),"
        " (1, 2, 'withdrawn', ?)",
        (NOW, NOW),
    )
    c.commit()


def test_pack_sections(store: Store) -> None:
    seed(store)
    pack = boardpack.board_pack(store, from_date=JUNE[0], to_date=JUNE[1])
    assert pack["period"] == {"from": "2026-06-01", "to": "2026-06-30", "days": 30}
    assert pack["previous_period"]["from"] == "2026-05-02"
    ops = pack["sections"]["operations"]
    assert ops["services_planned"] == 4
    assert ops["services_ran"] == 2
    assert ops["services_cancelled"] == 1
    assert ops["services_unrecorded"] == 1
    assert ops["completion_rate_percent"] == 66.7
    assert ops["punctuality_rate_percent"] == 50.0
    assert ops["delay_minutes_by_cause"] == {"locomotive": 15}
    pax = pack["sections"]["passengers"]
    assert pax["passengers"] == 6
    assert pax["net_cents"] == 6600
    retail = pack["sections"]["retail"]
    assert retail["total_cents"] == 2700
    assert retail["refunded_sales"] == 1
    membership = pack["sections"]["membership"]
    assert membership["members_joined"] == 1
    assert membership["members_lapsed"] == 1
    assert membership["donation_total_cents"] == 6000
    assert membership["gift_aided_donations"]["cents"] == 5000
    charters = pack["sections"]["charters"]
    assert charters["hire_value_cents"] == 90000
    assert charters["cancellation_fees"]["cents"] == 5000
    invoicing = pack["sections"]["invoicing"]
    assert invoicing["cash_received_cents"] == 40000
    assert invoicing["overdue_at_period_end"] == 1
    safety = pack["sections"]["safety"]
    assert safety["incidents"] == 2
    assert safety["serious"] == 1
    assert safety["notifiable_unnotified"] == 1
    maintenance = pack["sections"]["maintenance"]
    assert maintenance["defects_opened"] == 1
    assert maintenance["defects_closed"] == 1
    assert maintenance["open_defects_by_severity"] == {"safety": 1}
    assert maintenance["workshop_cost_cents"] == 25000
    people = pack["sections"]["people"]
    assert people["places_needed"] == 3
    assert people["places_filled"] == 1
    assert people["fill_rate_percent"] == 33.3
    fleet = pack["sections"]["fleet"]
    assert fleet["boiler_certificates_expiring_90d"] == 1
    assert fleet["exams_due_90d"] == 1


def test_headline_and_deltas(store: Store) -> None:
    seed(store)
    pack = boardpack.board_pack(store, from_date=JUNE[0], to_date=JUNE[1])
    # 6600 tickets + 2700 retail + 3000 membership + 6000 donations
    # + 90000 charters.
    assert pack["headline"]["income_cents"] == 108300
    assert pack["previous_headline"]["income_cents"] == 2400
    assert pack["headline_deltas"]["income_cents"] == 105900
    assert pack["headline"]["passengers"] == 6
    assert pack["headline_deltas"]["passengers"] == 4
    assert pack["headline_income"]["formatted"]


def test_attention_flags(store: Store) -> None:
    seed(store)
    pack = boardpack.board_pack(store, from_date=JUNE[0], to_date=JUNE[1])
    text = " ".join(pack["attention"])
    assert "notifiable" in text
    assert "overdue" in text
    assert "no recorded outcome" in text
    assert "boiler certificate" in text
    assert "unfilled" in text


def test_empty_period_is_honest_zeroes(store: Store) -> None:
    pack = boardpack.board_pack(
        store, from_date=date(2026, 1, 1), to_date=date(2026, 1, 31)
    )
    assert pack["headline"]["income_cents"] == 0
    ops = pack["sections"]["operations"]
    assert ops["completion_rate_percent"] is None
    assert ops["punctuality_rate_percent"] is None
    assert pack["attention"] == []


def test_period_validation(store: Store) -> None:
    with pytest.raises(ValidationError):
        boardpack.board_pack(
            store, from_date=date(2026, 6, 30), to_date=date(2026, 6, 1)
        )
    with pytest.raises(ValidationError):
        boardpack.board_pack(
            store, from_date=date(2025, 1, 1), to_date=date(2026, 6, 1)
        )
    pack = boardpack.board_pack(
        store, from_date=date(2026, 6, 1), to_date=date(2026, 6, 1)
    )
    assert pack["period"]["days"] == 1
    assert pack["previous_period"]["from"] == "2026-05-31"
