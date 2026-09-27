"""Append-only schema migrations.

Each migration is ``(version, sql)`` and is applied once, in order, to
any database older than that version. Never edit a shipped migration:
add a new one. ``SCHEMA_VERSION`` is the newest version and
``TABLES`` lists every application table (used by export/backup and by
the migration tests that upgrade from every earlier version).
"""

from __future__ import annotations

# Invoice charge sources, widened append-only as billing features land.
# A partial unique index on (source_type, source_id) makes each charge
# invoicable exactly once, however often the issuing step is retried.
INVOICE_SOURCE_TYPES: tuple[str, ...] = (
    "charter_deposit",
    "charter_balance",
    "charter_cancellation",
    "group_deposit",
    "group_balance",
    "group_cancellation",
    "event_fee",
    "event_cancellation",
    "hire_fee",
    "hire_cancellation",
    "tenancy_rent",
    "tenancy_dilapidations",
    "artefact_loan",
    "parking_permit",
)

_MIGRATION_1 = """
CREATE TABLE stations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    milepost_m INTEGER NOT NULL CHECK (milepost_m >= 0),
    platforms INTEGER NOT NULL CHECK (platforms >= 1),
    has_loop INTEGER NOT NULL DEFAULT 0 CHECK (has_loop IN (0, 1)),
    has_water INTEGER NOT NULL DEFAULT 0 CHECK (has_water IN (0, 1)),
    has_coal INTEGER NOT NULL DEFAULT 0 CHECK (has_coal IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'seasonal', 'closed')),
    opened_year INTEGER CHECK (opened_year BETWEEN 1800 AND 2100),
    created_at TEXT NOT NULL
);
CREATE TABLE sections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    from_station_id INTEGER NOT NULL REFERENCES stations(id),
    to_station_id INTEGER NOT NULL REFERENCES stations(id),
    length_m INTEGER NOT NULL CHECK (length_m > 0),
    track TEXT NOT NULL DEFAULT 'single' CHECK (track IN ('single', 'double')),
    gradient_denominator INTEGER NOT NULL DEFAULT 0
        CHECK (gradient_denominator = 0 OR gradient_denominator >= 20),
    speed_limit_kmh INTEGER NOT NULL CHECK (speed_limit_kmh BETWEEN 5 AND 160),
    token_block INTEGER NOT NULL DEFAULT 1 CHECK (token_block IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'restricted', 'closed')),
    created_at TEXT NOT NULL,
    CHECK (from_station_id <> to_station_id)
);
CREATE TABLE audit_log (
    id INTEGER PRIMARY KEY,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    entity TEXT NOT NULL,
    entity_id INTEGER,
    details TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_sections_from ON sections(from_station_id);
CREATE INDEX idx_sections_to ON sections(to_station_id);
CREATE INDEX idx_audit_entity ON audit_log(entity, entity_id);
"""

_MIGRATION_2 = """
CREATE TABLE locomotives (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    name TEXT,
    kind TEXT NOT NULL CHECK (kind IN ('steam', 'diesel')),
    wheel_arrangement TEXT NOT NULL,
    built_year INTEGER CHECK (built_year BETWEEN 1800 AND 2100),
    weight_kg INTEGER NOT NULL CHECK (weight_kg > 0),
    max_trailing_kg INTEGER NOT NULL CHECK (max_trailing_kg > 0),
    max_speed_kmh INTEGER NOT NULL CHECK (max_speed_kmh BETWEEN 5 AND 160),
    tractive_effort_deci_kn INTEGER NOT NULL CHECK (tractive_effort_deci_kn > 0),
    boiler_cert_expires TEXT,
    exam_due TEXT NOT NULL,
    home_station_id INTEGER REFERENCES stations(id),
    status TEXT NOT NULL DEFAULT 'stored'
        CHECK (status IN ('operational', 'maintenance', 'stored', 'withdrawn')),
    created_at TEXT NOT NULL,
    CHECK (kind <> 'steam' OR boiler_cert_expires IS NOT NULL),
    CHECK (kind <> 'diesel' OR boiler_cert_expires IS NULL)
);
CREATE TABLE vehicles (
    id INTEGER PRIMARY KEY,
    number TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL
        CHECK (kind IN ('carriage', 'brake_van', 'wagon', 'van')),
    seats INTEGER NOT NULL DEFAULT 0 CHECK (seats >= 0),
    payload_kg INTEGER NOT NULL DEFAULT 0 CHECK (payload_kg >= 0),
    weight_kg INTEGER NOT NULL CHECK (weight_kg > 0),
    length_m INTEGER NOT NULL CHECK (length_m > 0),
    brake_type TEXT NOT NULL
        CHECK (brake_type IN ('vacuum', 'air', 'hand', 'none')),
    exam_due TEXT NOT NULL,
    home_station_id INTEGER REFERENCES stations(id),
    status TEXT NOT NULL DEFAULT 'stored'
        CHECK (status IN ('operational', 'maintenance', 'stored', 'withdrawn')),
    created_at TEXT NOT NULL,
    CHECK (kind <> 'carriage' OR seats > 0),
    CHECK (kind = 'carriage' OR seats = 0)
);
CREATE INDEX idx_locomotives_status ON locomotives(status);
CREATE INDEX idx_vehicles_status ON vehicles(status);
"""

_MIGRATION_3 = """
ALTER TABLE locomotives ADD COLUMN length_m INTEGER NOT NULL DEFAULT 15
    CHECK (length_m BETWEEN 3 AND 40);
ALTER TABLE stations ADD COLUMN platform_length_m INTEGER NOT NULL DEFAULT 120
    CHECK (platform_length_m BETWEEN 10 AND 500);
CREATE TABLE formations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    purpose TEXT NOT NULL CHECK (purpose IN ('passenger', 'freight', 'mixed')),
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'ready', 'disbanded')),
    created_at TEXT NOT NULL
);
CREATE TABLE formation_vehicles (
    formation_id INTEGER NOT NULL REFERENCES formations(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    position INTEGER NOT NULL CHECK (position >= 1),
    PRIMARY KEY (formation_id, vehicle_id),
    UNIQUE (formation_id, position)
);
CREATE TABLE services (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL,
    service_date TEXT NOT NULL,
    formation_id INTEGER NOT NULL REFERENCES formations(id),
    from_station_id INTEGER NOT NULL REFERENCES stations(id),
    to_station_id INTEGER NOT NULL REFERENCES stations(id),
    depart_min INTEGER NOT NULL CHECK (depart_min BETWEEN 0 AND 1439),
    arrive_min INTEGER NOT NULL CHECK (arrive_min BETWEEN 0 AND 1439),
    kind TEXT NOT NULL DEFAULT 'timetabled'
        CHECK (kind IN ('timetabled', 'special', 'charter', 'empty')),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'confirmed', 'cancelled', 'completed')),
    created_at TEXT NOT NULL,
    UNIQUE (code, service_date),
    CHECK (from_station_id <> to_station_id),
    CHECK (arrive_min > depart_min)
);
CREATE INDEX idx_services_date ON services(service_date, status);
CREATE INDEX idx_formation_vehicles_vehicle ON formation_vehicles(vehicle_id);
"""

_MIGRATION_4 = """
CREATE TABLE people (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'volunteer'
        CHECK (kind IN ('staff', 'volunteer')),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'left')),
    home_station_id INTEGER REFERENCES stations(id),
    joined_on TEXT NOT NULL,
    max_weekly_minutes INTEGER NOT NULL CHECK (max_weekly_minutes > 0),
    created_at TEXT NOT NULL
);
CREATE TABLE competencies (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN ('driver', 'fireman', 'guard',
        'signalman', 'shunter', 'ticket_inspector', 'station_master')),
    assessed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    UNIQUE (person_id, role),
    CHECK (expires_on > assessed_on)
);
CREATE TABLE route_knowledge (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    expires_on TEXT NOT NULL,
    UNIQUE (person_id, section_id)
);
CREATE TABLE unavailability (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    from_date TEXT NOT NULL,
    to_date TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    CHECK (to_date >= from_date)
);
CREATE TABLE roster_assignments (
    id INTEGER PRIMARY KEY,
    service_id INTEGER NOT NULL REFERENCES services(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN ('driver', 'fireman', 'guard',
        'signalman', 'shunter', 'ticket_inspector', 'station_master')),
    status TEXT NOT NULL DEFAULT 'assigned'
        CHECK (status IN ('assigned', 'confirmed', 'withdrawn')),
    created_at TEXT NOT NULL,
    UNIQUE (service_id, person_id)
);
CREATE INDEX idx_roster_person ON roster_assignments(person_id, status);
CREATE INDEX idx_roster_service ON roster_assignments(service_id, status);
CREATE INDEX idx_competencies_expiry ON competencies(expires_on);
"""

_MIGRATION_5 = """
CREATE TABLE fares (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL
        CHECK (category IN ('adult', 'child', 'senior', 'member', 'group')),
    journey TEXT NOT NULL
        CHECK (journey IN ('single', 'return', 'day_rover')),
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    group_min INTEGER NOT NULL DEFAULT 1 CHECK (group_min >= 1),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL,
    CHECK (category <> 'group' OR group_min >= 2),
    CHECK (category = 'group' OR group_min = 1)
);
CREATE TABLE bookings (
    id INTEGER PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE,
    service_id INTEGER NOT NULL REFERENCES services(id),
    fare_id INTEGER NOT NULL REFERENCES fares(id),
    customer_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    party_size INTEGER NOT NULL CHECK (party_size BETWEEN 1 AND 200),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    status TEXT NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved', 'paid', 'checked_in', 'cancelled')),
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_bookings_service ON bookings(service_id, status);
"""

_MIGRATION_6 = """
CREATE TABLE defects (
    id INTEGER PRIMARY KEY,
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    title TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'safety')),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'in_progress', 'resolved', 'deferred')),
    reported_on TEXT NOT NULL,
    reported_by TEXT NOT NULL,
    resolved_on TEXT,
    resolution TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (vehicle_id IS NULL)),
    CHECK (status <> 'resolved' OR resolved_on IS NOT NULL)
);
CREATE TABLE workshop_jobs (
    id INTEGER PRIMARY KEY,
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    defect_id INTEGER REFERENCES defects(id),
    title TEXT NOT NULL,
    kind TEXT NOT NULL
        CHECK (kind IN ('exam', 'repair', 'overhaul', 'inspection')),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'in_progress', 'completed', 'cancelled')),
    scheduled_on TEXT NOT NULL,
    completed_on TEXT,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (vehicle_id IS NULL)),
    CHECK (status <> 'completed' OR completed_on IS NOT NULL)
);
CREATE INDEX idx_defects_asset ON defects(locomotive_id, vehicle_id, status);
CREATE INDEX idx_jobs_status ON workshop_jobs(status, scheduled_on);
"""

_MIGRATION_7 = """
CREATE TABLE fuel_stocks (
    id INTEGER PRIMARY KEY,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    commodity TEXT NOT NULL CHECK (commodity IN ('coal', 'diesel', 'water')),
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    capacity INTEGER NOT NULL CHECK (capacity > 0),
    reorder_level INTEGER NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
    avg_unit_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (avg_unit_cost_cents >= 0),
    created_at TEXT NOT NULL,
    UNIQUE (station_id, commodity),
    CHECK (quantity <= capacity),
    CHECK (reorder_level < capacity)
);
CREATE TABLE fuel_movements (
    id INTEGER PRIMARY KEY,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    commodity TEXT NOT NULL CHECK (commodity IN ('coal', 'diesel', 'water')),
    kind TEXT NOT NULL CHECK (kind IN ('delivery', 'issue', 'adjustment')),
    quantity INTEGER NOT NULL CHECK (quantity <> 0),
    locomotive_id INTEGER REFERENCES locomotives(id),
    service_id INTEGER REFERENCES services(id),
    unit_cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (unit_cost_cents >= 0),
    total_cents INTEGER NOT NULL DEFAULT 0 CHECK (total_cents >= 0),
    on_date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (kind <> 'issue' OR locomotive_id IS NOT NULL),
    CHECK (kind = 'issue' OR locomotive_id IS NULL),
    CHECK (service_id IS NULL OR kind = 'issue')
);
CREATE INDEX idx_fuel_movements_date ON fuel_movements(on_date, commodity);
CREATE INDEX idx_fuel_movements_loco ON fuel_movements(locomotive_id, on_date);
"""

_MIGRATION_8 = """
CREATE TABLE inspections (
    id INTEGER PRIMARY KEY,
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('track', 'signalling', 'structure', 'vegetation', 'level_crossing')),
    inspected_on TEXT NOT NULL,
    inspector TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('pass', 'advisory', 'fail')),
    next_due TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((section_id IS NULL) <> (station_id IS NULL)),
    CHECK (next_due > inspected_on)
);
CREATE TABLE inspection_findings (
    id INTEGER PRIMARY KEY,
    inspection_id INTEGER NOT NULL REFERENCES inspections(id),
    title TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'safety')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'closed')),
    due_on TEXT NOT NULL,
    closed_on TEXT,
    closure TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'closed' OR closed_on IS NOT NULL)
);
CREATE TABLE possessions (
    id INTEGER PRIMARY KEY,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    possession_date TEXT NOT NULL,
    starts_min INTEGER NOT NULL CHECK (starts_min BETWEEN 0 AND 1439),
    ends_min INTEGER NOT NULL CHECK (ends_min BETWEEN 1 AND 1440),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'active', 'completed', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (ends_min > starts_min)
);
CREATE INDEX idx_inspections_target ON inspections(section_id, station_id, kind);
CREATE INDEX idx_findings_status ON inspection_findings(status, due_on);
CREATE INDEX idx_possessions_section ON possessions(section_id, possession_date);
"""

_MIGRATION_9 = """
CREATE TABLE membership_types (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    duration_months INTEGER NOT NULL CHECK (duration_months >= 0),
    max_people INTEGER NOT NULL DEFAULT 1 CHECK (max_people >= 1),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL
);
CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    type_id INTEGER NOT NULL REFERENCES membership_types(id),
    people INTEGER NOT NULL DEFAULT 1 CHECK (people >= 1),
    joined_on TEXT NOT NULL,
    expires_on TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'lapsed', 'cancelled')),
    gift_aid INTEGER NOT NULL DEFAULT 0 CHECK (gift_aid IN (0, 1)),
    created_at TEXT NOT NULL
);
CREATE TABLE member_payments (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id),
    kind TEXT NOT NULL CHECK (kind IN ('join', 'renewal')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    period_from TEXT NOT NULL,
    period_to TEXT,
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE donations (
    id INTEGER PRIMARY KEY,
    member_id INTEGER REFERENCES members(id),
    donor_name TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    purpose TEXT NOT NULL DEFAULT 'general',
    gift_aid INTEGER NOT NULL DEFAULT 0 CHECK (gift_aid IN (0, 1)),
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_members_status ON members(status, expires_on);
CREATE INDEX idx_donations_date ON donations(on_date);
"""

_MIGRATION_10 = """
CREATE TABLE customers (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL DEFAULT 'individual'
        CHECK (kind IN ('individual', 'organisation')),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'blocked')),
    created_at TEXT NOT NULL
);
CREATE TABLE invoices (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'issued', 'part_paid', 'paid', 'void')),
    issued_on TEXT,
    due_on TEXT,
    void_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status = 'draft' OR status = 'void' OR issued_on IS NOT NULL)
);
CREATE TABLE invoice_lines (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'charter_deposit',
            'charter_balance', 'charter_cancellation')),
    source_id INTEGER,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (amount_cents = quantity * unit_cents),
    CHECK ((source_type = 'manual') = (source_id IS NULL))
);
CREATE UNIQUE INDEX idx_invoice_lines_source
    ON invoice_lines(source_type, source_id) WHERE source_id IS NOT NULL;
CREATE TABLE invoice_payments (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL
        CHECK (method IN ('card', 'cash', 'bank', 'cheque')),
    reference TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE charters (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    kind TEXT NOT NULL
        CHECK (kind IN ('charter_train', 'footplate', 'station_event')),
    formation_id INTEGER REFERENCES formations(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    station_id INTEGER REFERENCES stations(id),
    from_station_id INTEGER REFERENCES stations(id),
    to_station_id INTEGER REFERENCES stations(id),
    hire_date TEXT NOT NULL,
    starts_min INTEGER NOT NULL CHECK (starts_min BETWEEN 0 AND 1439),
    ends_min INTEGER NOT NULL CHECK (ends_min BETWEEN 1 AND 1440),
    party_size INTEGER NOT NULL DEFAULT 1 CHECK (party_size >= 1),
    price_cents INTEGER CHECK (price_cents IS NULL OR price_cents > 0),
    deposit_cents INTEGER NOT NULL DEFAULT 0 CHECK (deposit_cents >= 0),
    status TEXT NOT NULL DEFAULT 'enquiry'
        CHECK (status IN ('enquiry', 'quoted', 'confirmed',
            'completed', 'cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancellation_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cancellation_fee_cents >= 0),
    refund_due_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refund_due_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (ends_min > starts_min),
    CHECK (kind <> 'charter_train' OR (formation_id IS NOT NULL
        AND from_station_id IS NOT NULL AND to_station_id IS NOT NULL
        AND from_station_id <> to_station_id)),
    CHECK (kind <> 'footplate' OR locomotive_id IS NOT NULL),
    CHECK (kind <> 'station_event' OR station_id IS NOT NULL),
    CHECK (price_cents IS NULL OR deposit_cents <= price_cents),
    CHECK (status <> 'cancelled' OR cancelled_on IS NOT NULL)
);
CREATE INDEX idx_invoices_customer ON invoices(customer_id, status);
CREATE INDEX idx_invoice_payments_date ON invoice_payments(on_date);
CREATE INDEX idx_charters_date ON charters(hire_date, status);
CREATE INDEX idx_charters_customer ON charters(customer_id, status);
"""

_MIGRATION_11 = """
CREATE TABLE incidents (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('derailment', 'collision', 'spad',
        'near_miss', 'level_crossing', 'trespass', 'passenger_injury',
        'staff_injury', 'fire', 'infrastructure_failure', 'other')),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'serious')),
    occurred_on TEXT NOT NULL,
    occurred_min INTEGER CHECK (occurred_min BETWEEN 0 AND 1439),
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    service_id INTEGER REFERENCES services(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    reported_by_person_id INTEGER REFERENCES people(id),
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    immediate_action TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'reported'
        CHECK (status IN ('reported', 'investigating', 'actions_pending',
            'closed')),
    notifiable INTEGER NOT NULL DEFAULT 0 CHECK (notifiable IN (0, 1)),
    notified_on TEXT,
    root_cause TEXT NOT NULL DEFAULT '',
    closed_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (status <> 'closed' OR closed_on IS NOT NULL),
    CHECK (notified_on IS NULL OR notifiable = 1)
);
CREATE TABLE incident_people (
    incident_id INTEGER NOT NULL REFERENCES incidents(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN ('driver', 'fireman', 'guard',
        'signalman', 'shunter', 'witness', 'injured', 'reporter')),
    note TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (incident_id, person_id, role)
);
CREATE TABLE incident_actions (
    id INTEGER PRIMARY KEY,
    incident_id INTEGER NOT NULL REFERENCES incidents(id),
    title TEXT NOT NULL,
    owner_person_id INTEGER REFERENCES people(id),
    due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'done')),
    completed_on TEXT,
    completion TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'done' OR completed_on IS NOT NULL)
);
CREATE INDEX idx_incidents_status ON incidents(status, occurred_on);
CREATE INDEX idx_incident_actions_due ON incident_actions(status, due_on);
"""

_MIGRATION_12 = """
CREATE TABLE products (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL
        CHECK (category IN ('retail', 'book', 'model', 'clothing',
            'food', 'drink')),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    stock_qty INTEGER NOT NULL DEFAULT 0 CHECK (stock_qty >= 0),
    reorder_level INTEGER NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL
);
CREATE TABLE product_movements (
    id INTEGER PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id),
    kind TEXT NOT NULL
        CHECK (kind IN ('delivery', 'adjustment', 'wastage', 'sale',
            'refund')),
    quantity INTEGER NOT NULL CHECK (quantity <> 0),
    unit_cost_cents INTEGER CHECK (unit_cost_cents IS NULL
        OR unit_cost_cents >= 0),
    reason TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE sales (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    member_id INTEGER REFERENCES members(id),
    sold_on TEXT NOT NULL,
    payment_method TEXT NOT NULL CHECK (payment_method IN ('card', 'cash')),
    subtotal_cents INTEGER NOT NULL CHECK (subtotal_cents >= 0),
    discount_cents INTEGER NOT NULL DEFAULT 0 CHECK (discount_cents >= 0),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    status TEXT NOT NULL DEFAULT 'completed'
        CHECK (status IN ('completed', 'refunded')),
    refunded_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (total_cents = subtotal_cents - discount_cents),
    CHECK (status <> 'refunded' OR refunded_on IS NOT NULL)
);
CREATE TABLE sale_lines (
    id INTEGER PRIMARY KEY,
    sale_id INTEGER NOT NULL REFERENCES sales(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity >= 1),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents > 0),
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    CHECK (amount_cents = quantity * unit_price_cents)
);
CREATE TABLE cash_ups (
    id INTEGER PRIMARY KEY,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    on_date TEXT NOT NULL,
    expected_cash_cents INTEGER NOT NULL CHECK (expected_cash_cents >= 0),
    counted_cents INTEGER NOT NULL CHECK (counted_cents >= 0),
    variance_cents INTEGER NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (station_id, on_date),
    CHECK (variance_cents = counted_cents - expected_cash_cents)
);
CREATE INDEX idx_products_station ON products(station_id, status);
CREATE INDEX idx_sales_date ON sales(sold_on, station_id, status);
CREATE INDEX idx_product_movements ON product_movements(product_id, on_date);
"""

_MIGRATION_13 = """
CREATE TABLE weather_observations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    condition TEXT NOT NULL CHECK (condition IN ('clear', 'heat',
        'high_wind', 'fog', 'flood', 'snow', 'ice', 'leaf_fall',
        'lightning')),
    observed_on TEXT NOT NULL,
    observed_min INTEGER NOT NULL CHECK (observed_min BETWEEN 0 AND 1439),
    temperature_c_x10 INTEGER
        CHECK (temperature_c_x10 BETWEEN -300 AND 500),
    wind_kmh INTEGER CHECK (wind_kmh BETWEEN 0 AND 250),
    visibility_m INTEGER CHECK (visibility_m BETWEEN 0 AND 100000),
    rainfall_mm_x10 INTEGER CHECK (rainfall_mm_x10 BETWEEN 0 AND 10000),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((station_id IS NULL) <> (section_id IS NULL))
);
CREATE TABLE weather_restrictions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    observation_id INTEGER REFERENCES weather_observations(id),
    cause TEXT NOT NULL CHECK (cause IN ('heat', 'high_wind', 'fog',
        'flood', 'snow', 'ice', 'leaf_fall', 'lightning')),
    kind TEXT NOT NULL CHECK (kind IN ('speed', 'closure')),
    max_speed_kmh INTEGER CHECK (max_speed_kmh BETWEEN 5 AND 160),
    starts_on TEXT NOT NULL,
    starts_min INTEGER NOT NULL CHECK (starts_min BETWEEN 0 AND 1439),
    ends_on TEXT NOT NULL,
    ends_min INTEGER NOT NULL CHECK (ends_min BETWEEN 1 AND 1440),
    status TEXT NOT NULL DEFAULT 'imposed'
        CHECK (status IN ('imposed', 'lifted', 'expired', 'cancelled')),
    reason TEXT NOT NULL,
    closed_on TEXT,
    closed_min INTEGER CHECK (closed_min BETWEEN 0 AND 1440),
    closure_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'speed') = (max_speed_kmh IS NOT NULL)),
    CHECK (ends_on > starts_on
        OR (ends_on = starts_on AND ends_min > starts_min)),
    CHECK (status = 'imposed' OR closed_on IS NOT NULL)
);
CREATE INDEX idx_weather_obs_date
    ON weather_observations(observed_on, condition);
CREATE INDEX idx_weather_restr_section
    ON weather_restrictions(section_id, status, starts_on, ends_on);
"""

_MIGRATION_14 = """
-- Widen invoice charge sources for group bookings. SQLite cannot alter
-- a CHECK, so the table is rebuilt and copied; the once-only partial
-- unique index is recreated on the new table.
CREATE TABLE invoice_lines_new (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'charter_deposit',
            'charter_balance', 'charter_cancellation', 'group_deposit',
            'group_balance', 'group_cancellation')),
    source_id INTEGER,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (amount_cents = quantity * unit_cents),
    CHECK ((source_type = 'manual') = (source_id IS NULL))
);
INSERT INTO invoice_lines_new SELECT * FROM invoice_lines;
DROP TABLE invoice_lines;
ALTER TABLE invoice_lines_new RENAME TO invoice_lines;
CREATE UNIQUE INDEX idx_invoice_lines_source
    ON invoice_lines(source_type, source_id) WHERE source_id IS NOT NULL;
CREATE TABLE group_bookings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    organiser TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'provisional'
        CHECK (status IN ('provisional', 'deposit_pending', 'confirmed',
            'completed', 'cancelled', 'expired')),
    paying_passengers INTEGER NOT NULL CHECK (paying_passengers >= 1),
    free_places INTEGER NOT NULL DEFAULT 0 CHECK (free_places >= 0),
    party_size INTEGER NOT NULL CHECK (party_size >= 1),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    deposit_cents INTEGER NOT NULL CHECK (deposit_cents >= 0),
    hold_expires_on TEXT NOT NULL,
    reserved_vehicle_id INTEGER REFERENCES vehicles(id),
    notes TEXT NOT NULL DEFAULT '',
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancellation_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cancellation_fee_cents >= 0),
    refund_due_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refund_due_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (party_size = paying_passengers + free_places),
    CHECK (deposit_cents <= total_cents),
    CHECK (status <> 'cancelled' OR cancelled_on IS NOT NULL)
);
CREATE TABLE group_booking_lines (
    id INTEGER PRIMARY KEY,
    group_booking_id INTEGER NOT NULL REFERENCES group_bookings(id),
    fare_id INTEGER NOT NULL REFERENCES fares(id),
    quantity INTEGER NOT NULL CHECK (quantity >= 1),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    CHECK (amount_cents = quantity * unit_price_cents),
    UNIQUE (group_booking_id, fare_id)
);
CREATE INDEX idx_group_bookings_service
    ON group_bookings(service_id, status);
CREATE INDEX idx_group_bookings_customer
    ON group_bookings(customer_id, status);
"""

_MIGRATION_15 = """
-- Widen invoice charge sources again for special-event trains, by the
-- same rebuild-and-copy as v14.
CREATE TABLE invoice_lines_new (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'charter_deposit',
            'charter_balance', 'charter_cancellation', 'group_deposit',
            'group_balance', 'group_cancellation', 'event_fee',
            'event_cancellation')),
    source_id INTEGER,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (amount_cents = quantity * unit_cents),
    CHECK ((source_type = 'manual') = (source_id IS NULL))
);
INSERT INTO invoice_lines_new SELECT * FROM invoice_lines;
DROP TABLE invoice_lines;
ALTER TABLE invoice_lines_new RENAME TO invoice_lines;
CREATE UNIQUE INDEX idx_invoice_lines_source
    ON invoice_lines(source_type, source_id) WHERE source_id IS NOT NULL;
CREATE TABLE event_trains (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    service_id INTEGER NOT NULL UNIQUE REFERENCES services(id),
    theme TEXT NOT NULL CHECK (theme IN ('gala', 'santa_special',
        'dining', 'murder_mystery', 'photography', 'real_ale')),
    title TEXT NOT NULL,
    organiser_customer_id INTEGER REFERENCES customers(id),
    capacity INTEGER NOT NULL CHECK (capacity >= 1),
    ticket_price_cents INTEGER NOT NULL CHECK (ticket_price_cents >= 0),
    event_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (event_fee_cents >= 0),
    sales_open_on TEXT NOT NULL,
    sales_close_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'on_sale', 'closed', 'completed',
            'cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancellation_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cancellation_fee_cents >= 0),
    refund_due_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refund_due_cents >= 0),
    ticket_refunds_cents INTEGER NOT NULL DEFAULT 0
        CHECK (ticket_refunds_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (sales_close_on >= sales_open_on),
    CHECK (event_fee_cents = 0 OR organiser_customer_id IS NOT NULL),
    CHECK (status <> 'cancelled' OR cancelled_on IS NOT NULL)
);
CREATE TABLE event_bookings (
    id INTEGER PRIMARY KEY,
    reference TEXT NOT NULL UNIQUE,
    event_id INTEGER NOT NULL REFERENCES event_trains(id),
    customer_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    party_size INTEGER NOT NULL CHECK (party_size BETWEEN 1 AND 50),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    status TEXT NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved', 'paid', 'checked_in', 'cancelled')),
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (total_cents = party_size * unit_price_cents),
    CHECK (refund_cents <= total_cents)
);
CREATE INDEX idx_event_bookings_event
    ON event_bookings(event_id, status);
CREATE INDEX idx_event_trains_status ON event_trains(status);
"""

_MIGRATION_16 = """
CREATE TABLE timetable_patterns (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    formation_id INTEGER NOT NULL REFERENCES formations(id),
    from_station_id INTEGER NOT NULL REFERENCES stations(id),
    to_station_id INTEGER NOT NULL REFERENCES stations(id),
    depart_min INTEGER NOT NULL CHECK (depart_min BETWEEN 0 AND 1439),
    arrive_min INTEGER NOT NULL CHECK (arrive_min BETWEEN 0 AND 1439),
    kind TEXT NOT NULL DEFAULT 'timetabled'
        CHECK (kind IN ('timetabled', 'special', 'charter', 'empty')),
    weekdays_mask INTEGER NOT NULL CHECK (weekdays_mask BETWEEN 1 AND 127),
    season_start TEXT NOT NULL,
    season_end TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'active', 'suspended', 'retired')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (from_station_id <> to_station_id),
    CHECK (arrive_min > depart_min),
    CHECK (season_end >= season_start)
);
CREATE TABLE pattern_exceptions (
    id INTEGER PRIMARY KEY,
    pattern_id INTEGER NOT NULL REFERENCES timetable_patterns(id),
    exception_date TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('cancelled', 'retimed')),
    depart_min INTEGER CHECK (depart_min BETWEEN 0 AND 1439),
    arrive_min INTEGER CHECK (arrive_min BETWEEN 0 AND 1439),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (pattern_id, exception_date),
    CHECK ((kind = 'retimed') = (depart_min IS NOT NULL)),
    CHECK ((kind = 'retimed') = (arrive_min IS NOT NULL)),
    CHECK (depart_min IS NULL OR arrive_min > depart_min)
);
CREATE TABLE pattern_generations (
    id INTEGER PRIMARY KEY,
    pattern_id INTEGER NOT NULL REFERENCES timetable_patterns(id),
    service_date TEXT NOT NULL,
    service_id INTEGER NOT NULL UNIQUE REFERENCES services(id),
    created_at TEXT NOT NULL,
    UNIQUE (pattern_id, service_date)
);
CREATE INDEX idx_patterns_status ON timetable_patterns(status);
CREATE INDEX idx_pattern_generations_date
    ON pattern_generations(service_date);
"""

_MIGRATION_17 = """
CREATE TABLE service_actuals (
    id INTEGER PRIMARY KEY,
    service_id INTEGER NOT NULL UNIQUE REFERENCES services(id),
    outcome TEXT NOT NULL
        CHECK (outcome IN ('ran', 'part_cancelled', 'cancelled')),
    actual_depart_min INTEGER CHECK (actual_depart_min BETWEEN 0 AND 1439),
    actual_arrive_min INTEGER CHECK (actual_arrive_min BETWEEN 0 AND 1439),
    reason_code TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL,
    amended_at TEXT,
    CHECK ((outcome = 'ran') = (actual_arrive_min IS NOT NULL)),
    CHECK (outcome <> 'cancelled' OR actual_depart_min IS NULL),
    CHECK (outcome = 'cancelled' OR actual_depart_min IS NOT NULL),
    CHECK (actual_arrive_min IS NULL
        OR actual_arrive_min > actual_depart_min)
);
CREATE TABLE delay_events (
    id INTEGER PRIMARY KEY,
    actual_id INTEGER NOT NULL REFERENCES service_actuals(id),
    station_id INTEGER REFERENCES stations(id),
    minutes INTEGER NOT NULL CHECK (minutes BETWEEN 1 AND 600),
    cause_code TEXT NOT NULL CHECK (cause_code IN ('locomotive',
        'crew', 'signalling', 'weather', 'passengers', 'infrastructure',
        'late_inbound', 'other')),
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_delay_events_actual ON delay_events(actual_id);
CREATE INDEX idx_delay_events_cause ON delay_events(cause_code);
"""

_MIGRATION_18 = """
CREATE TABLE duty_shifts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER REFERENCES stations(id),
    role TEXT NOT NULL CHECK (role IN ('station_host', 'booking_office',
        'cafe', 'shop', 'lineside', 'museum_guide', 'cleaner', 'car_park')),
    shift_date TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 0 AND 1439),
    needed_count INTEGER NOT NULL DEFAULT 1
        CHECK (needed_count BETWEEN 1 AND 50),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'completed', 'cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (end_min > start_min)
);
CREATE TABLE shift_signups (
    id INTEGER PRIMARY KEY,
    shift_id INTEGER NOT NULL REFERENCES duty_shifts(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'signed_up'
        CHECK (status IN ('signed_up', 'waitlisted', 'withdrawn',
            'completed', 'no_show')),
    created_at TEXT NOT NULL,
    UNIQUE (shift_id, person_id)
);
CREATE INDEX idx_duty_shifts_date ON duty_shifts(shift_date, status);
CREATE INDEX idx_shift_signups_person ON shift_signups(person_id, status);
"""

_MIGRATION_19 = """
CREATE TABLE pass_types (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL
        CHECK (category IN ('adult', 'child', 'senior', 'member')),
    duration_days INTEGER NOT NULL CHECK (duration_days BETWEEN 1 AND 1095),
    price_cents INTEGER NOT NULL CHECK (price_cents >= 0),
    member_discount_percent INTEGER NOT NULL DEFAULT 0
        CHECK (member_discount_percent BETWEEN 0 AND 90),
    replacement_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (replacement_fee_cents >= 0),
    admin_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (admin_fee_cents >= 0),
    zone_from_station_id INTEGER REFERENCES stations(id),
    zone_to_station_id INTEGER REFERENCES stations(id),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL,
    CHECK ((zone_from_station_id IS NULL) = (zone_to_station_id IS NULL)),
    CHECK (zone_from_station_id IS NULL
        OR zone_from_station_id <> zone_to_station_id),
    CHECK (category <> 'member' OR member_discount_percent = 0)
);
CREATE TABLE travel_passes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    pass_type_id INTEGER NOT NULL REFERENCES pass_types(id),
    holder_name TEXT NOT NULL,
    holder_category TEXT NOT NULL
        CHECK (holder_category IN ('adult', 'child', 'senior', 'member')),
    member_id INTEGER REFERENCES members(id),
    customer_id INTEGER REFERENCES customers(id),
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    duration_days INTEGER NOT NULL CHECK (duration_days BETWEEN 1 AND 1095),
    zone_from_station_id INTEGER REFERENCES stations(id),
    zone_to_station_id INTEGER REFERENCES stations(id),
    list_price_cents INTEGER NOT NULL CHECK (list_price_cents >= 0),
    discount_cents INTEGER NOT NULL DEFAULT 0 CHECK (discount_cents >= 0),
    price_paid_cents INTEGER NOT NULL CHECK (price_paid_cents >= 0),
    replacement_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (replacement_fee_cents >= 0),
    admin_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (admin_fee_cents >= 0),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'blocked', 'surrendered', 'expired',
            'replaced')),
    issued_on TEXT NOT NULL,
    replaces_pass_id INTEGER REFERENCES travel_passes(id),
    blocked_on TEXT,
    block_reason TEXT NOT NULL DEFAULT ''
        CHECK (block_reason IN ('', 'lost', 'stolen', 'damaged')),
    surrendered_on TEXT,
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (valid_to >= valid_from),
    CHECK (price_paid_cents = list_price_cents - discount_cents),
    CHECK ((zone_from_station_id IS NULL) = (zone_to_station_id IS NULL)),
    CHECK (holder_category <> 'member' OR member_id IS NOT NULL),
    CHECK (status <> 'blocked' OR blocked_on IS NOT NULL),
    CHECK (status <> 'surrendered' OR surrendered_on IS NOT NULL),
    CHECK (refund_cents <= price_paid_cents)
);
CREATE TABLE pass_uses (
    id INTEGER PRIMARY KEY,
    pass_id INTEGER NOT NULL REFERENCES travel_passes(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    used_on TEXT NOT NULL,
    board_station_id INTEGER NOT NULL REFERENCES stations(id),
    alight_station_id INTEGER NOT NULL REFERENCES stations(id),
    created_at TEXT NOT NULL,
    UNIQUE (pass_id, service_id),
    CHECK (board_station_id <> alight_station_id)
);
CREATE TABLE pass_payments (
    id INTEGER PRIMARY KEY,
    pass_id INTEGER NOT NULL REFERENCES travel_passes(id),
    kind TEXT NOT NULL
        CHECK (kind IN ('issue', 'replacement_fee', 'refund')),
    amount_cents INTEGER NOT NULL,
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((kind = 'refund') = (amount_cents <= 0)),
    CHECK (kind = 'refund' OR amount_cents >= 0)
);
CREATE INDEX idx_travel_passes_status
    ON travel_passes(status, valid_to);
CREATE INDEX idx_travel_passes_member ON travel_passes(member_id, status);
CREATE INDEX idx_pass_uses_pass ON pass_uses(pass_id, used_on);
CREATE INDEX idx_pass_payments_date ON pass_payments(on_date, kind);
"""


_MIGRATION_20 = """
CREATE TABLE lost_items (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL CHECK (category IN ('umbrella', 'clothing',
        'bag', 'electronics', 'documents', 'jewellery', 'keys', 'toy',
        'perishable', 'other')),
    description TEXT NOT NULL,
    found_on TEXT NOT NULL,
    found_by TEXT NOT NULL,
    finder_contact TEXT NOT NULL DEFAULT '',
    found_where TEXT NOT NULL
        CHECK (found_where IN ('station', 'service', 'carriage')),
    storage_station_id INTEGER NOT NULL REFERENCES stations(id),
    service_id INTEGER REFERENCES services(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    retention_days INTEGER NOT NULL CHECK (retention_days >= 0),
    dispose_after TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'stored'
        CHECK (status IN ('stored', 'claimed', 'disposed')),
    disposed_on TEXT,
    disposal_method TEXT NOT NULL DEFAULT ''
        CHECK (disposal_method IN ('', 'charity', 'destroyed',
            'returned_to_finder', 'auction')),
    disposal_proceeds_cents INTEGER NOT NULL DEFAULT 0
        CHECK (disposal_proceeds_cents >= 0),
    disposal_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (found_where <> 'service' OR service_id IS NOT NULL),
    CHECK (found_where <> 'carriage' OR vehicle_id IS NOT NULL),
    CHECK (found_where <> 'station'
        OR (service_id IS NULL AND vehicle_id IS NULL)),
    CHECK (dispose_after >= found_on),
    CHECK (status <> 'disposed' OR disposed_on IS NOT NULL),
    CHECK (disposal_method = 'auction' OR disposal_proceeds_cents = 0)
);
CREATE TABLE lost_enquiries (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    enquirer_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    customer_id INTEGER REFERENCES customers(id),
    category TEXT NOT NULL CHECK (category IN ('umbrella', 'clothing',
        'bag', 'electronics', 'documents', 'jewellery', 'keys', 'toy',
        'perishable', 'other')),
    description TEXT NOT NULL,
    lost_on TEXT NOT NULL,
    station_id INTEGER REFERENCES stations(id),
    service_id INTEGER REFERENCES services(id),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'matched', 'closed')),
    matched_item_id INTEGER REFERENCES lost_items(id),
    closed_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'matched' OR matched_item_id IS NOT NULL)
);
CREATE TABLE lost_claims (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL UNIQUE REFERENCES lost_items(id),
    enquiry_id INTEGER REFERENCES lost_enquiries(id),
    customer_id INTEGER REFERENCES customers(id),
    claimant_name TEXT NOT NULL,
    id_type TEXT NOT NULL CHECK (id_type IN ('passport', 'driving_licence',
        'railcard', 'membership_card', 'other')),
    claimed_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_lost_items_status ON lost_items(status, dispose_after);
CREATE INDEX idx_lost_items_category ON lost_items(category, status);
CREATE INDEX idx_lost_enquiries_status ON lost_enquiries(status, lost_on);
"""

_MIGRATION_21 = """
CREATE TABLE compensation_claims (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    claimant_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    submitted_on TEXT NOT NULL,
    outcome TEXT NOT NULL
        CHECK (outcome IN ('ran', 'part_cancelled', 'cancelled')),
    delay_min INTEGER CHECK (delay_min IS NULL OR delay_min >= 0),
    percent INTEGER NOT NULL CHECK (percent IN (25, 50, 100)),
    basis_cents INTEGER NOT NULL CHECK (basis_cents > 0),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    status TEXT NOT NULL DEFAULT 'submitted'
        CHECK (status IN ('submitted', 'approved', 'rejected', 'paid')),
    decided_on TEXT,
    decided_by TEXT NOT NULL DEFAULT '',
    rejection_reason TEXT NOT NULL DEFAULT '',
    paid_on TEXT,
    payment_method TEXT NOT NULL DEFAULT ''
        CHECK (payment_method IN ('', 'cash', 'card', 'bank', 'voucher')),
    created_at TEXT NOT NULL,
    CHECK ((outcome = 'ran') = (delay_min IS NOT NULL)),
    CHECK (amount_cents <= basis_cents),
    CHECK (status = 'submitted' OR decided_on IS NOT NULL),
    CHECK (status <> 'rejected' OR rejection_reason <> ''),
    CHECK ((status = 'paid') = (paid_on IS NOT NULL)),
    CHECK ((status = 'paid') = (payment_method <> '')),
    CHECK (decided_on IS NULL OR decided_on >= submitted_on),
    CHECK (paid_on IS NULL OR paid_on >= decided_on)
);
-- One live claim per booking; a rejected claim may be re-submitted
-- (the passenger appeals with better evidence), a paid one may not.
CREATE UNIQUE INDEX idx_compensation_live_booking
    ON compensation_claims(booking_id) WHERE status <> 'rejected';
CREATE INDEX idx_compensation_status
    ON compensation_claims(status, submitted_on);
"""

_MIGRATION_22 = """
-- Gift vouchers. Redeeming one against an invoice pays that invoice,
-- so invoice payment methods widen to include 'voucher' by the same
-- rebuild-and-copy as v14/v15.
CREATE TABLE invoice_payments_new (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL
        CHECK (method IN ('card', 'cash', 'bank', 'cheque', 'voucher')),
    reference TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
INSERT INTO invoice_payments_new SELECT * FROM invoice_payments;
DROP TABLE invoice_payments;
ALTER TABLE invoice_payments_new RENAME TO invoice_payments;
CREATE TABLE gift_vouchers (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    purchaser_name TEXT NOT NULL,
    recipient_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    face_cents INTEGER NOT NULL CHECK (face_cents > 0),
    balance_cents INTEGER NOT NULL CHECK (balance_cents >= 0),
    issued_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'exhausted', 'expired', 'cancelled')),
    cancelled_on TEXT,
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (balance_cents <= face_cents),
    CHECK (expires_on > issued_on),
    CHECK ((status = 'exhausted') = (balance_cents = 0 AND cancelled_on IS NULL)),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL)),
    CHECK (refund_cents <= face_cents)
);
CREATE TABLE voucher_redemptions (
    id INTEGER PRIMARY KEY,
    voucher_id INTEGER NOT NULL REFERENCES gift_vouchers(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    target_kind TEXT NOT NULL CHECK (target_kind IN ('booking', 'invoice')),
    booking_id INTEGER REFERENCES bookings(id),
    invoice_id INTEGER REFERENCES invoices(id),
    redeemed_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((target_kind = 'booking') = (booking_id IS NOT NULL)),
    CHECK ((target_kind = 'invoice') = (invoice_id IS NOT NULL))
);
CREATE INDEX idx_vouchers_status ON gift_vouchers(status, expires_on);
CREATE INDEX idx_redemptions_voucher
    ON voucher_redemptions(voucher_id, redeemed_on);
"""

_MIGRATION_23 = """
CREATE TABLE fare_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    service_id INTEGER NOT NULL REFERENCES services(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    passengers_checked INTEGER NOT NULL CHECK (passengers_checked >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE penalty_notices (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    inspection_id INTEGER NOT NULL REFERENCES fare_inspections(id),
    passenger_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL CHECK (reason IN ('no_ticket', 'wrong_ticket',
        'expired_ticket', 'no_railcard', 'over_travel', 'other')),
    fare_id INTEGER NOT NULL REFERENCES fares(id),
    fare_cents INTEGER NOT NULL CHECK (fare_cents >= 0),
    penalty_cents INTEGER NOT NULL CHECK (penalty_cents > 0),
    issued_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'issued'
        CHECK (status IN ('issued', 'appealed', 'upheld', 'cancelled',
            'paid', 'escalated', 'written_off')),
    appeal_on TEXT,
    appeal_reason TEXT NOT NULL DEFAULT '',
    decided_on TEXT,
    decision_reason TEXT NOT NULL DEFAULT '',
    paid_on TEXT,
    paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    payment_method TEXT NOT NULL DEFAULT ''
        CHECK (payment_method IN ('', 'cash', 'card', 'bank')),
    escalated_on TEXT,
    admin_fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (admin_fee_cents >= 0),
    written_off_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (penalty_cents >= fare_cents),
    CHECK (status <> 'issued' OR appeal_on IS NULL),
    CHECK (status NOT IN ('appealed', 'upheld', 'cancelled')
        OR appeal_on IS NOT NULL),
    CHECK (status <> 'appealed' OR decided_on IS NULL),
    CHECK (status NOT IN ('upheld', 'cancelled') OR decided_on IS NOT NULL),
    CHECK ((status = 'paid') = (paid_on IS NOT NULL)),
    CHECK ((status = 'paid') = (payment_method <> '')),
    CHECK (escalated_on IS NOT NULL
        OR status NOT IN ('escalated', 'written_off')),
    CHECK (admin_fee_cents = 0 OR escalated_on IS NOT NULL),
    CHECK (status <> 'written_off' OR written_off_reason <> '')
);
CREATE INDEX idx_inspections_service ON fare_inspections(service_id);
CREATE INDEX idx_notices_status ON penalty_notices(status, issued_on);
"""

_MIGRATION_24 = """
CREATE TABLE station_access (
    station_id INTEGER PRIMARY KEY REFERENCES stations(id),
    step_free INTEGER NOT NULL DEFAULT 0 CHECK (step_free IN (0, 1)),
    boarding_ramp INTEGER NOT NULL DEFAULT 0
        CHECK (boarding_ramp IN (0, 1)),
    accessible_toilet INTEGER NOT NULL DEFAULT 0
        CHECK (accessible_toilet IN (0, 1)),
    hearing_loop INTEGER NOT NULL DEFAULT 0 CHECK (hearing_loop IN (0, 1)),
    staffed_from_min INTEGER
        CHECK (staffed_from_min IS NULL
            OR staffed_from_min BETWEEN 0 AND 1439),
    staffed_to_min INTEGER
        CHECK (staffed_to_min IS NULL OR staffed_to_min BETWEEN 0 AND 1439),
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    CHECK ((staffed_from_min IS NULL) = (staffed_to_min IS NULL)),
    CHECK (staffed_from_min IS NULL OR staffed_to_min > staffed_from_min),
    CHECK (boarding_ramp = 0 OR step_free = 1)
);
CREATE TABLE assistance_requests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    passenger_name TEXT NOT NULL,
    board_station_id INTEGER NOT NULL REFERENCES stations(id),
    alight_station_id INTEGER NOT NULL REFERENCES stations(id),
    need TEXT NOT NULL CHECK (need IN ('ramp', 'wheelchair_space',
        'escort', 'visual', 'hearing', 'quiet_seat')),
    wheelchair_spaces INTEGER NOT NULL DEFAULT 0
        CHECK (wheelchair_spaces BETWEEN 0 AND 8),
    companions INTEGER NOT NULL DEFAULT 0 CHECK (companions >= 0),
    meet_minutes_before INTEGER NOT NULL DEFAULT 20
        CHECK (meet_minutes_before BETWEEN 5 AND 90),
    assigned_person_id INTEGER REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'requested'
        CHECK (status IN ('requested', 'confirmed', 'declined',
            'completed', 'no_show', 'cancelled')),
    requested_on TEXT NOT NULL,
    decided_on TEXT,
    decision_reason TEXT NOT NULL DEFAULT '',
    closed_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (board_station_id <> alight_station_id),
    CHECK ((need = 'wheelchair_space') = (wheelchair_spaces > 0)),
    CHECK (status NOT IN ('confirmed', 'declined')
        OR decided_on IS NOT NULL),
    CHECK (status <> 'declined' OR decision_reason <> ''),
    CHECK ((status IN ('completed', 'no_show', 'cancelled'))
        = (closed_on IS NOT NULL))
);
CREATE UNIQUE INDEX idx_assistance_live
    ON assistance_requests(booking_id, need)
    WHERE status IN ('requested', 'confirmed');
CREATE INDEX idx_assistance_status
    ON assistance_requests(status, requested_on);
"""
_MIGRATION_25 = """
CREATE TABLE cycle_reservations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    board_station_id INTEGER NOT NULL REFERENCES stations(id),
    alight_station_id INTEGER NOT NULL REFERENCES stations(id),
    item_kind TEXT NOT NULL CHECK (item_kind IN ('cycle', 'tandem',
        'folding_cycle', 'pram', 'large_luggage')),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 50),
    spaces INTEGER NOT NULL CHECK (spaces > 0),
    fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
    status TEXT NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('waitlisted', 'reserved', 'paid', 'loaded',
            'collected', 'cancelled', 'no_show')),
    reserved_on TEXT NOT NULL,
    paid_on TEXT,
    paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    payment_method TEXT NOT NULL DEFAULT ''
        CHECK (payment_method IN ('', 'cash', 'card', 'bank')),
    cancelled_on TEXT,
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    closed_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (board_station_id <> alight_station_id),
    CHECK (spaces >= quantity),
    CHECK (refund_cents <= paid_cents),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL)),
    CHECK (status NOT IN ('paid', 'loaded', 'collected', 'no_show')
        OR paid_on IS NOT NULL),
    CHECK ((status IN ('loaded', 'collected', 'no_show'))
        = (closed_on IS NOT NULL))
);
CREATE INDEX idx_cycles_status ON cycle_reservations(status, reserved_on);
CREATE INDEX idx_cycles_booking ON cycle_reservations(booking_id);
"""
_MIGRATION_26 = """
CREATE TABLE catering_orders (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    serve_station_id INTEGER NOT NULL REFERENCES stations(id),
    total_cents INTEGER NOT NULL CHECK (total_cents >= 0),
    allergy INTEGER NOT NULL DEFAULT 0 CHECK (allergy IN (0, 1)),
    dietary_notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'placed'
        CHECK (status IN ('placed', 'paid', 'preparing', 'served',
            'cancelled', 'no_show')),
    placed_on TEXT NOT NULL,
    paid_on TEXT,
    paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    payment_method TEXT NOT NULL DEFAULT ''
        CHECK (payment_method IN ('', 'cash', 'card', 'bank')),
    cancelled_on TEXT,
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    closed_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (allergy = 0 OR dietary_notes <> ''),
    CHECK (refund_cents <= paid_cents),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL)),
    CHECK (status NOT IN ('paid', 'preparing', 'served', 'no_show')
        OR paid_on IS NOT NULL),
    CHECK ((status IN ('preparing', 'served', 'no_show'))
        = (closed_on IS NOT NULL))
);
CREATE TABLE catering_lines (
    id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES catering_orders(id),
    product_id INTEGER NOT NULL REFERENCES products(id),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 50),
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
    UNIQUE (order_id, product_id)
);
CREATE INDEX idx_catering_status ON catering_orders(status, placed_on);
CREATE INDEX idx_catering_lines_order ON catering_lines(order_id);
"""

_MIGRATION_27 = """
-- Passenger feedback and complaints.  A case hangs off the booking,
-- service, station or incident it is about; acknowledgement and
-- resolution due dates are stamped from the severity promise at
-- record time (and tightened on escalation), so the overdue chase
-- list is a plain date comparison.
CREATE TABLE feedback_cases (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL
        CHECK (kind IN ('complaint', 'compliment', 'suggestion')),
    category TEXT NOT NULL CHECK (category IN ('punctuality',
        'cleanliness', 'staff', 'fares', 'catering', 'accessibility',
        'safety', 'facilities', 'booking', 'other')),
    severity TEXT NOT NULL DEFAULT 'normal'
        CHECK (severity IN ('low', 'normal', 'high')),
    channel TEXT NOT NULL DEFAULT 'email'
        CHECK (channel IN ('email', 'phone', 'in_person', 'letter',
            'social')),
    reporter_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    booking_id INTEGER REFERENCES bookings(id),
    service_id INTEGER REFERENCES services(id),
    station_id INTEGER REFERENCES stations(id),
    incident_id INTEGER REFERENCES incidents(id),
    owner_person_id INTEGER REFERENCES people(id),
    subject TEXT NOT NULL,
    details TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'new'
        CHECK (status IN ('new', 'acknowledged', 'investigating',
            'resolved', 'closed')),
    received_on TEXT NOT NULL,
    ack_due TEXT NOT NULL,
    resolve_due TEXT NOT NULL,
    acknowledged_on TEXT,
    resolved_on TEXT,
    resolution TEXT NOT NULL DEFAULT '',
    goodwill_cents INTEGER NOT NULL DEFAULT 0 CHECK (goodwill_cents >= 0),
    goodwill_method TEXT NOT NULL DEFAULT ''
        CHECK (goodwill_method IN ('', 'cash', 'card', 'bank', 'voucher')),
    satisfaction INTEGER CHECK (satisfaction BETWEEN 1 AND 5),
    reopen_count INTEGER NOT NULL DEFAULT 0 CHECK (reopen_count >= 0),
    created_at TEXT NOT NULL,
    CHECK (kind <> 'complaint' OR contact <> ''),
    CHECK (kind <> 'compliment' OR severity = 'low'),
    CHECK (kind <> 'complaint' OR category <> 'safety'
        OR severity = 'high'),
    CHECK ((goodwill_cents > 0) = (goodwill_method <> '')),
    CHECK (status = 'new' OR acknowledged_on IS NOT NULL),
    CHECK ((status IN ('resolved', 'closed')) = (resolved_on IS NOT NULL)),
    CHECK (ack_due <= resolve_due)
);
CREATE INDEX idx_feedback_status ON feedback_cases(status, resolve_due);
CREATE INDEX idx_feedback_received ON feedback_cases(received_on);
"""

_MIGRATION_28 = """
-- Training and competency assessment.  A course grants a role
-- competency for validity_months from assessment (or nothing, for an
-- induction); sessions snapshot capacity and duration-derived end;
-- enrolments carry the result and the expiry the pass granted, so
-- the training record and the competency table can be reconciled.
CREATE TABLE training_courses (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    kind TEXT NOT NULL
        CHECK (kind IN ('competency', 'refresher', 'induction')),
    role TEXT NOT NULL DEFAULT ''
        CHECK (role IN ('', 'driver', 'fireman', 'guard', 'signalman',
            'shunter', 'ticket_inspector', 'station_master')),
    prerequisite_role TEXT NOT NULL DEFAULT ''
        CHECK (prerequisite_role IN ('', 'driver', 'fireman', 'guard',
            'signalman', 'shunter', 'ticket_inspector',
            'station_master')),
    validity_months INTEGER NOT NULL CHECK (validity_months BETWEEN 1 AND 120),
    duration_minutes INTEGER NOT NULL
        CHECK (duration_minutes BETWEEN 30 AND 960),
    capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 100),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL,
    CHECK ((kind = 'induction') = (role = '')),
    CHECK (prerequisite_role <> role OR prerequisite_role = '')
);
CREATE TABLE training_sessions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    course_id INTEGER NOT NULL REFERENCES training_courses(id),
    session_date TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 1 AND 1440),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    instructor_person_id INTEGER NOT NULL REFERENCES people(id),
    capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 100),
    status TEXT NOT NULL DEFAULT 'scheduled'
        CHECK (status IN ('scheduled', 'completed', 'cancelled')),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (end_min > start_min),
    CHECK ((status = 'cancelled') = (cancel_reason <> ''))
);
CREATE TABLE training_enrolments (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES training_sessions(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'enrolled'
        CHECK (status IN ('enrolled', 'waitlisted', 'withdrawn',
            'passed', 'failed', 'no_show')),
    enrolled_on TEXT NOT NULL,
    score INTEGER CHECK (score BETWEEN 0 AND 100),
    competency_expires_on TEXT,
    UNIQUE (session_id, person_id),
    CHECK (status <> 'no_show' OR score IS NULL),
    CHECK (competency_expires_on IS NULL OR status = 'passed')
);
CREATE INDEX idx_training_sessions_date
    ON training_sessions(session_date, status);
CREATE INDEX idx_training_enrolments_person
    ON training_enrolments(person_id, status);
"""

_MIGRATION_29 = """
-- Volunteer expenses.  A claim is one person's out-of-pocket cost for
-- the railway: mileage is priced from miles and a snapshotted rate,
-- everything else is the amount on the receipt.  Approval may cut the
-- amount (with a reason) but never raise it, and the approver is never
-- the claimant, so the money trail always has two names on it.
CREATE TABLE expense_claims (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    shift_id INTEGER REFERENCES duty_shifts(id),
    category TEXT NOT NULL
        CHECK (category IN ('mileage', 'travel', 'meals', 'uniform',
            'tools', 'other')),
    description TEXT NOT NULL,
    incurred_on TEXT NOT NULL,
    submitted_on TEXT NOT NULL,
    miles_x10 INTEGER CHECK (miles_x10 BETWEEN 1 AND 5000),
    rate_cents_per_mile INTEGER
        CHECK (rate_cents_per_mile BETWEEN 1 AND 200),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    receipt_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'submitted'
        CHECK (status IN ('submitted', 'approved', 'rejected', 'paid',
            'withdrawn')),
    approved_cents INTEGER CHECK (approved_cents > 0),
    decided_on TEXT,
    decided_by TEXT NOT NULL DEFAULT '',
    decision_reason TEXT NOT NULL DEFAULT '',
    paid_on TEXT,
    paid_method TEXT NOT NULL DEFAULT ''
        CHECK (paid_method IN ('', 'bank', 'cash', 'cheque')),
    created_at TEXT NOT NULL,
    CHECK ((category = 'mileage')
        = (miles_x10 IS NOT NULL AND rate_cents_per_mile IS NOT NULL)),
    CHECK (submitted_on >= incurred_on),
    CHECK (approved_cents IS NULL OR approved_cents <= amount_cents),
    CHECK ((status IN ('approved', 'paid')) = (approved_cents IS NOT NULL)),
    CHECK ((status IN ('approved', 'rejected', 'paid'))
        = (decided_on IS NOT NULL AND decided_by <> '')),
    CHECK ((status = 'paid') = (paid_on IS NOT NULL AND paid_method <> '')),
    CHECK (paid_on IS NULL OR paid_on >= decided_on)
);
CREATE INDEX idx_expense_person ON expense_claims(person_id, status);
CREATE INDEX idx_expense_incurred ON expense_claims(incurred_on, status);
"""

_MIGRATION_30 = """
-- Lineside photography permits.  Nobody goes lineside on a heritage
-- railway without a safety briefing, so a permit hangs off a briefing
-- that must outlive it; the permit itself names the sections it
-- covers, snapshots its fee (members pay less), and only becomes
-- usable once paid.  Revoking a briefing for a safety breach leaves
-- the permit on the books but every check against it fails.
CREATE TABLE safety_briefings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    holder_name TEXT NOT NULL,
    contact TEXT NOT NULL DEFAULT '',
    briefed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    instructor_person_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'revoked')),
    revoke_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (expires_on > briefed_on),
    CHECK ((status = 'revoked') = (revoke_reason <> ''))
);
CREATE TABLE photo_permits (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    briefing_id INTEGER NOT NULL REFERENCES safety_briefings(id),
    member_id INTEGER REFERENCES members(id),
    kind TEXT NOT NULL CHECK (kind IN ('day', 'season')),
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'active', 'cancelled')),
    paid_cents INTEGER CHECK (paid_cents >= 0),
    paid_on TEXT,
    paid_method TEXT NOT NULL DEFAULT ''
        CHECK (paid_method IN ('', 'card', 'cash', 'bank')),
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (valid_to >= valid_from),
    CHECK (kind <> 'day' OR valid_to = valid_from),
    CHECK (status <> 'active'
        OR (paid_cents IS NOT NULL AND paid_on IS NOT NULL
            AND paid_method <> '')),
    CHECK (status <> 'pending'
        OR (paid_cents IS NULL AND paid_on IS NULL AND paid_method = '')),
    CHECK ((status = 'cancelled') = (cancel_reason <> '')),
    CHECK (refund_cents <= COALESCE(paid_cents, 0))
);
CREATE TABLE permit_sections (
    permit_id INTEGER NOT NULL REFERENCES photo_permits(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    PRIMARY KEY (permit_id, section_id)
);
CREATE INDEX idx_briefings_holder ON safety_briefings(holder_name, status);
CREATE INDEX idx_permits_validity ON photo_permits(status, valid_from, valid_to);
"""

_MIGRATION_31 = """
-- Reserved seats.  A booking holds party-size seats in the abstract;
-- a seat reservation pins named seats in a named carriage of the
-- formation actually running, for a small fee.  The partial unique
-- index is the guarantee that matters: one live reservation per seat
-- per service, whatever the application code believes.  Released
-- seats (and seats whose booking was cancelled) return to the pool.
CREATE TABLE seat_reservations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    booking_id INTEGER NOT NULL REFERENCES bookings(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    seat_number INTEGER NOT NULL CHECK (seat_number >= 1),
    fee_cents INTEGER NOT NULL CHECK (fee_cents >= 0),
    status TEXT NOT NULL DEFAULT 'held'
        CHECK (status IN ('held', 'paid', 'released')),
    paid_cents INTEGER CHECK (paid_cents >= 0),
    paid_on TEXT,
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    released_on TEXT,
    release_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'paid'
        OR (paid_cents IS NOT NULL AND paid_on IS NOT NULL)),
    CHECK (status <> 'held'
        OR (paid_cents IS NULL AND paid_on IS NULL)),
    CHECK (status <> 'released'
        OR (released_on IS NOT NULL AND release_reason <> '')),
    CHECK (refund_cents <= COALESCE(paid_cents, 0))
);
CREATE UNIQUE INDEX idx_seat_live_unique
    ON seat_reservations(service_id, vehicle_id, seat_number)
    WHERE status IN ('held', 'paid');
CREATE INDEX idx_seat_booking ON seat_reservations(booking_id, status);
CREATE INDEX idx_seat_service ON seat_reservations(service_id, status);
"""

_MIGRATION_32 = """
-- Parcels office.  A parcel is accepted at one station for carriage to
-- another, priced by weight band and the distance the line actually
-- runs between them, loaded onto a named service, and held at the
-- destination against a storage fee once the grace days run out.
-- Every custody change is a parcel_events row, so the chain from
-- counter to guard's van to shelf to collector is on the record.
CREATE TABLE parcels (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    sender_name TEXT NOT NULL,
    recipient_name TEXT NOT NULL,
    from_station_id INTEGER NOT NULL REFERENCES stations(id),
    to_station_id INTEGER NOT NULL REFERENCES stations(id),
    description TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'standard'
        CHECK (kind IN ('standard', 'fragile', 'perishable', 'valuable')),
    weight_g INTEGER NOT NULL CHECK (weight_g BETWEEN 1 AND 50000),
    distance_m INTEGER NOT NULL CHECK (distance_m > 0),
    declared_value_cents INTEGER NOT NULL DEFAULT 0
        CHECK (declared_value_cents >= 0),
    charge_cents INTEGER NOT NULL CHECK (charge_cents > 0),
    paid_cents INTEGER NOT NULL CHECK (paid_cents >= 0),
    status TEXT NOT NULL DEFAULT 'accepted'
        CHECK (status IN ('accepted', 'loaded', 'arrived', 'collected',
            'returned', 'disposed', 'lost')),
    service_id INTEGER REFERENCES services(id),
    accepted_on TEXT NOT NULL,
    loaded_on TEXT,
    arrived_on TEXT,
    closed_on TEXT,
    collected_by TEXT NOT NULL DEFAULT '',
    storage_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (storage_fee_cents >= 0),
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    compensation_cents INTEGER NOT NULL DEFAULT 0
        CHECK (compensation_cents >= 0),
    close_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (from_station_id <> to_station_id),
    CHECK (kind <> 'valuable' OR declared_value_cents > 0),
    CHECK (status NOT IN ('loaded', 'arrived', 'collected')
        OR (service_id IS NOT NULL AND loaded_on IS NOT NULL)),
    CHECK (status NOT IN ('arrived', 'collected')
        OR arrived_on IS NOT NULL),
    CHECK (status <> 'collected'
        OR (closed_on IS NOT NULL AND collected_by <> '')),
    CHECK (status NOT IN ('returned', 'disposed', 'lost')
        OR (closed_on IS NOT NULL AND close_reason <> '')),
    CHECK (refund_cents <= paid_cents)
);
CREATE TABLE parcel_events (
    id INTEGER PRIMARY KEY,
    parcel_id INTEGER NOT NULL REFERENCES parcels(id),
    event TEXT NOT NULL
        CHECK (event IN ('accepted', 'loaded', 'arrived', 'collected',
            'returned', 'disposed', 'lost')),
    station_id INTEGER REFERENCES stations(id),
    service_id INTEGER REFERENCES services(id),
    actor TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_parcels_status ON parcels(status, accepted_on);
CREATE INDEX idx_parcels_destination ON parcels(to_station_id, status);
CREATE INDEX idx_parcel_events_parcel ON parcel_events(parcel_id, id);
"""

_MIGRATION_33 = """
-- Operating notices: the weekly operating notice and its urgent
-- cousins.  A notice is drafted, issued for a validity window, and
-- acknowledged by every crew member whose roles it applies to; a
-- safety-critical notice scoped to a section blocks a rostered crew
-- member who has not read it from being called ready.  Superseding
-- withdraws the old notice on the record rather than editing it.
CREATE TABLE operating_notices (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    category TEXT NOT NULL DEFAULT 'general'
        CHECK (category IN ('safety', 'speed', 'engineering', 'event',
            'general')),
    severity TEXT NOT NULL DEFAULT 'info'
        CHECK (severity IN ('info', 'important', 'safety_critical')),
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    applies_to_roles TEXT NOT NULL DEFAULT '',
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'issued', 'withdrawn', 'expired')),
    supersedes_id INTEGER REFERENCES operating_notices(id),
    issued_on TEXT,
    issued_by TEXT NOT NULL DEFAULT '',
    withdrawn_on TEXT,
    withdraw_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (valid_to >= valid_from),
    CHECK (status <> 'issued'
        OR (issued_on IS NOT NULL AND issued_by <> '')),
    CHECK (status <> 'withdrawn'
        OR (withdrawn_on IS NOT NULL AND withdraw_reason <> '')),
    CHECK (category NOT IN ('safety', 'speed')
        OR section_id IS NOT NULL OR station_id IS NOT NULL)
);
CREATE TABLE notice_acknowledgements (
    id INTEGER PRIMARY KEY,
    notice_id INTEGER NOT NULL REFERENCES operating_notices(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    acknowledged_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (notice_id, person_id)
);
CREATE INDEX idx_op_notices_status
    ON operating_notices(status, valid_from, valid_to);
CREATE INDEX idx_op_notice_acks_person ON notice_acknowledgements(person_id);
"""

_MIGRATION_34 = """
-- Block register: the signalman's train register book.  On a
-- token-block section one train at a time is accepted, enters and
-- clears; the partial unique index is the interlocking, guaranteeing
-- a section can never hold two live movements whatever the
-- application believes.  Times are minutes after midnight on the
-- operating date, as everywhere else.
CREATE TABLE block_movements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    signalman_id INTEGER NOT NULL REFERENCES people(id),
    direction TEXT NOT NULL CHECK (direction IN ('down', 'up')),
    status TEXT NOT NULL DEFAULT 'accepted'
        CHECK (status IN ('accepted', 'entered', 'cleared', 'cancelled')),
    operating_date TEXT NOT NULL,
    accepted_min INTEGER NOT NULL CHECK (accepted_min BETWEEN 0 AND 1439),
    entered_min INTEGER CHECK (entered_min BETWEEN 0 AND 1439),
    cleared_min INTEGER CHECK (cleared_min BETWEEN 0 AND 1439),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'entered' OR entered_min IS NOT NULL),
    CHECK (status <> 'cleared'
        OR (entered_min IS NOT NULL AND cleared_min IS NOT NULL)),
    CHECK (entered_min IS NULL OR entered_min >= accepted_min),
    CHECK (cleared_min IS NULL OR cleared_min >= entered_min),
    CHECK ((status = 'cancelled') = (cancel_reason <> ''))
);
CREATE UNIQUE INDEX idx_block_section_live
    ON block_movements(section_id)
    WHERE status IN ('accepted', 'entered');
CREATE INDEX idx_block_date ON block_movements(operating_date, status);
CREATE INDEX idx_block_service ON block_movements(service_id);
"""

_MIGRATION_35 = """
-- Level crossings: each stands on a section at a milepost, manned
-- ones naming a keeper.  One open fault per category per crossing
-- is enforced by a partial unique index; inspections carry their
-- result so a failed crossing stays closed until one passes.
CREATE TABLE crossings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    milepost_m INTEGER NOT NULL CHECK (milepost_m BETWEEN 0 AND 500000),
    kind TEXT NOT NULL
        CHECK (kind IN ('manned', 'automatic', 'footpath',
                        'accommodation')),
    road_name TEXT NOT NULL DEFAULT '',
    keeper_id INTEGER REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'closed', 'removed')),
    inspection_interval_days INTEGER NOT NULL
        CHECK (inspection_interval_days BETWEEN 7 AND 365),
    commissioned_on TEXT NOT NULL,
    closed_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'manned') = (keeper_id IS NOT NULL)),
    CHECK ((status = 'open') = (closed_reason = ''))
);
CREATE INDEX idx_crossings_section ON crossings(section_id, status);
CREATE TABLE crossing_faults (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    crossing_id INTEGER NOT NULL REFERENCES crossings(id),
    category TEXT NOT NULL CHECK (category IN
        ('barriers', 'lights', 'telephone', 'surface', 'sightlines',
         'gates', 'other')),
    severity TEXT NOT NULL CHECK (severity IN ('caution', 'stop')),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'cleared')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    cleared_on TEXT,
    cleared_by_id INTEGER REFERENCES people(id),
    remedy TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'cleared')
        = (cleared_on IS NOT NULL AND cleared_by_id IS NOT NULL
           AND remedy <> '')),
    CHECK (cleared_on IS NULL OR cleared_on >= reported_on)
);
CREATE UNIQUE INDEX idx_crossing_fault_open
    ON crossing_faults(crossing_id, category) WHERE status = 'open';
CREATE TABLE crossing_inspections (
    id INTEGER PRIMARY KEY,
    crossing_id INTEGER NOT NULL REFERENCES crossings(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    inspected_on TEXT NOT NULL,
    result TEXT NOT NULL
        CHECK (result IN ('pass', 'pass_with_defects', 'fail')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result = 'pass' OR notes <> '')
);
CREATE INDEX idx_crossing_inspections
    ON crossing_inspections(crossing_id, inspected_on);
"""

_MIGRATION_36 = """
-- Fundraising appeals: a target, a window, optional matched funding
-- with a cap.  Pledges are promised then paid exactly; matching is
-- snapshotted per pledge as money lands.  Closing is arithmetic:
-- paid plus Gift Aid reclaim plus matched against the target.
CREATE TABLE appeals (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN
        ('locomotive', 'rolling_stock', 'station', 'track', 'general')),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'open', 'succeeded', 'failed',
                          'cancelled')),
    target_cents INTEGER NOT NULL CHECK (target_cents > 0),
    opens_on TEXT NOT NULL,
    closes_on TEXT NOT NULL,
    match_percent INTEGER NOT NULL DEFAULT 0
        CHECK (match_percent BETWEEN 0 AND 200),
    match_cap_cents INTEGER NOT NULL DEFAULT 0
        CHECK (match_cap_cents >= 0),
    closed_on TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (closes_on > opens_on),
    CHECK ((match_percent > 0) = (match_cap_cents > 0)),
    CHECK ((status IN ('succeeded', 'failed', 'cancelled'))
        = (closed_on IS NOT NULL AND close_reason <> ''))
);
CREATE TABLE appeal_pledges (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    appeal_id INTEGER NOT NULL REFERENCES appeals(id),
    member_id INTEGER REFERENCES members(id),
    donor_name TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    gift_aid INTEGER NOT NULL DEFAULT 0 CHECK (gift_aid IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'pledged'
        CHECK (status IN ('pledged', 'paid', 'cancelled', 'refunded')),
    pledged_on TEXT NOT NULL,
    paid_on TEXT,
    method TEXT CHECK (method IN ('cash', 'card', 'cheque', 'transfer')),
    matched_cents INTEGER NOT NULL DEFAULT 0 CHECK (matched_cents >= 0),
    refunded_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status IN ('paid', 'refunded'))
        = (paid_on IS NOT NULL AND method IS NOT NULL)),
    CHECK ((status = 'refunded') = (refunded_on IS NOT NULL)),
    CHECK (paid_on IS NULL OR paid_on >= pledged_on),
    CHECK (refunded_on IS NULL OR refunded_on >= paid_on)
);
CREATE INDEX idx_appeal_pledges ON appeal_pledges(appeal_id, status);
"""

_MIGRATION_37 = """
-- Steamings and boiler washouts: one locomotive in steam for one
-- day, lit and disposed by named crew, with coal, water and miles
-- recorded at disposal.  One live steaming per locomotive per day
-- is a partial unique index; washouts are the cycle baseline.
CREATE TABLE steamings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    driver_id INTEGER NOT NULL REFERENCES people(id),
    fireman_id INTEGER NOT NULL REFERENCES people(id),
    steaming_date TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN
        ('service', 'charter', 'test', 'light_engine', 'footplate')),
    status TEXT NOT NULL DEFAULT 'lit'
        CHECK (status IN ('lit', 'disposed', 'cancelled')),
    lit_up_min INTEGER NOT NULL CHECK (lit_up_min BETWEEN 0 AND 1439),
    disposed_min INTEGER CHECK (disposed_min BETWEEN 0 AND 1439),
    distance_m INTEGER CHECK (distance_m >= 0),
    coal_kg INTEGER CHECK (coal_kg >= 0),
    water_litres INTEGER CHECK (water_litres >= 0),
    notes TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (driver_id <> fireman_id),
    CHECK ((status = 'disposed') = (disposed_min IS NOT NULL
        AND distance_m IS NOT NULL AND coal_kg IS NOT NULL
        AND water_litres IS NOT NULL)),
    CHECK ((status = 'cancelled') = (cancel_reason <> '')),
    CHECK (disposed_min IS NULL OR disposed_min > lit_up_min)
);
CREATE UNIQUE INDEX idx_steaming_loco_day
    ON steamings(locomotive_id, steaming_date)
    WHERE status != 'cancelled';
CREATE TABLE boiler_washouts (
    id INTEGER PRIMARY KEY,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    washed_by_id INTEGER NOT NULL REFERENCES people(id),
    washed_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (locomotive_id, washed_on)
);
CREATE INDEX idx_washouts_loco ON boiler_washouts(locomotive_id, washed_on);
"""

_MIGRATION_38 = """
-- Fitness-to-run (FTR) exams: the daily examination a locomotive or
-- vehicle passes before it works, item by item, signed by a fitter.
-- The fitter role joins the competency list by the usual rebuild.
CREATE TABLE competencies_new (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN ('driver', 'fireman', 'guard',
        'signalman', 'shunter', 'ticket_inspector', 'station_master',
        'fitter')),
    assessed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    UNIQUE (person_id, role),
    CHECK (expires_on > assessed_on)
);
INSERT INTO competencies_new SELECT * FROM competencies;
DROP TABLE competencies;
ALTER TABLE competencies_new RENAME TO competencies;
CREATE INDEX idx_competencies_expiry ON competencies(expires_on);
CREATE TABLE ftr_exams (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    examiner_id INTEGER NOT NULL REFERENCES people(id),
    exam_date TEXT NOT NULL,
    exam_min INTEGER NOT NULL CHECK (exam_min BETWEEN 0 AND 1439),
    exam_type TEXT NOT NULL CHECK (exam_type IN ('daily', 'weekly')),
    result TEXT NOT NULL CHECK (result IN ('pass', 'conditional', 'fail')),
    valid_until TEXT NOT NULL,
    defect_id INTEGER REFERENCES defects(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (vehicle_id IS NULL)),
    CHECK (valid_until >= exam_date),
    CHECK ((result = 'fail') = (defect_id IS NOT NULL))
);
CREATE INDEX idx_ftr_loco ON ftr_exams(locomotive_id, exam_date);
CREATE INDEX idx_ftr_vehicle ON ftr_exams(vehicle_id, exam_date);
CREATE TABLE ftr_items (
    id INTEGER PRIMARY KEY,
    exam_id INTEGER NOT NULL REFERENCES ftr_exams(id),
    item TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('ok', 'attention', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    UNIQUE (exam_id, item),
    CHECK (result = 'ok' OR note <> '')
);
"""

_MIGRATION_39 = """
-- Overhaul projects: the long workshop jobs that take a locomotive
-- or vehicle out of traffic for months, with milestones, a budget,
-- cost entries and an optional fundraising appeal paying for it.
-- One active project per asset is a partial unique index.
CREATE TABLE overhaul_projects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    appeal_id INTEGER REFERENCES appeals(id),
    title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('boiler', 'general', 'intermediate', 'cosmetic')),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'active', 'on_hold',
                          'completed', 'cancelled')),
    budget_cents INTEGER NOT NULL CHECK (budget_cents > 0),
    target_date TEXT,
    started_on TEXT,
    completed_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (vehicle_id IS NULL)),
    CHECK (status <> 'planned' OR started_on IS NULL),
    CHECK (status NOT IN ('active', 'on_hold', 'completed')
        OR started_on IS NOT NULL),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK ((status = 'cancelled') = (cancel_reason <> '')),
    CHECK (completed_on IS NULL OR completed_on >= started_on)
);
CREATE UNIQUE INDEX idx_overhaul_active_loco
    ON overhaul_projects(locomotive_id)
    WHERE status = 'active' AND locomotive_id IS NOT NULL;
CREATE UNIQUE INDEX idx_overhaul_active_vehicle
    ON overhaul_projects(vehicle_id)
    WHERE status = 'active' AND vehicle_id IS NOT NULL;
CREATE TABLE overhaul_milestones (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES overhaul_projects(id),
    title TEXT NOT NULL,
    due_on TEXT,
    weight_percent INTEGER NOT NULL DEFAULT 0
        CHECK (weight_percent BETWEEN 0 AND 100),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'done', 'waived')),
    done_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'done') = (done_on IS NOT NULL)),
    CHECK (status <> 'waived' OR notes <> '')
);
CREATE INDEX idx_overhaul_milestones
    ON overhaul_milestones(project_id, status);
CREATE TABLE overhaul_costs (
    id INTEGER PRIMARY KEY,
    project_id INTEGER NOT NULL REFERENCES overhaul_projects(id),
    spent_on TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('materials', 'contractors', 'transport', 'inspection', 'other')),
    description TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_overhaul_costs ON overhaul_costs(project_id, spent_on);
"""

_MIGRATION_40 = """
-- Locomotive hires: visiting engines hired in for a gala, and home
-- engines hired out to a neighbour, billed by the day plus
-- transport.  Invoice charge sources widen by the usual rebuild.
CREATE TABLE invoice_lines_new (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'charter_deposit',
            'charter_balance', 'charter_cancellation', 'group_deposit',
            'group_balance', 'group_cancellation', 'event_fee',
            'event_cancellation', 'hire_fee', 'hire_cancellation')),
    source_id INTEGER,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (amount_cents = quantity * unit_cents),
    CHECK ((source_type = 'manual') = (source_id IS NULL))
);
INSERT INTO invoice_lines_new SELECT * FROM invoice_lines;
DROP TABLE invoice_lines;
ALTER TABLE invoice_lines_new RENAME TO invoice_lines;
CREATE UNIQUE INDEX idx_invoice_lines_source
    ON invoice_lines(source_type, source_id) WHERE source_id IS NOT NULL;
CREATE TABLE locomotive_hires (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    customer_id INTEGER NOT NULL REFERENCES customers(id),
    direction TEXT NOT NULL CHECK (direction IN ('in', 'out')),
    status TEXT NOT NULL DEFAULT 'booked'
        CHECK (status IN ('booked', 'active', 'returned', 'cancelled')),
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    daily_rate_cents INTEGER NOT NULL CHECK (daily_rate_cents > 0),
    transport_cents INTEGER NOT NULL DEFAULT 0
        CHECK (transport_cents >= 0),
    arrived_on TEXT,
    returned_on TEXT,
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancellation_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cancellation_fee_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on >= starts_on),
    CHECK ((status IN ('active', 'returned')) = (arrived_on IS NOT NULL)),
    CHECK ((status = 'returned') = (returned_on IS NOT NULL)),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL
        AND cancel_reason <> '')),
    CHECK (returned_on IS NULL OR returned_on >= arrived_on)
);
CREATE INDEX idx_hires_loco ON locomotive_hires(locomotive_id, starts_on);
"""

_MIGRATION_41 = """
-- Insurance: policies over real assets (or the railway's liability),
-- activated only when the premium is paid exactly, and claims that
-- erode an aggregate sum insured after the excess is taken off.
CREATE TABLE insurance_policies (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    insurer_id INTEGER NOT NULL REFERENCES customers(id),
    kind TEXT NOT NULL CHECK (kind IN ('locomotive', 'vehicle',
        'station', 'public_liability', 'employers_liability')),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    station_id INTEGER REFERENCES stations(id),
    status TEXT NOT NULL DEFAULT 'quoted'
        CHECK (status IN ('quoted', 'active', 'cancelled')),
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    sum_insured_cents INTEGER NOT NULL CHECK (sum_insured_cents > 0),
    premium_cents INTEGER NOT NULL CHECK (premium_cents > 0),
    excess_cents INTEGER NOT NULL DEFAULT 0 CHECK (excess_cents >= 0),
    premium_paid_on TEXT,
    premium_method TEXT NOT NULL DEFAULT '',
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    refund_cents INTEGER NOT NULL DEFAULT 0 CHECK (refund_cents >= 0),
    renewed_from_id INTEGER REFERENCES insurance_policies(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on >= starts_on),
    CHECK (excess_cents < sum_insured_cents),
    CHECK ((kind = 'locomotive') = (locomotive_id IS NOT NULL)),
    CHECK ((kind = 'vehicle') = (vehicle_id IS NOT NULL)),
    CHECK ((kind = 'station') = (station_id IS NOT NULL)),
    CHECK (status <> 'active' OR (premium_paid_on IS NOT NULL
        AND premium_method <> '')),
    CHECK (status <> 'quoted' OR premium_paid_on IS NULL),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL
        AND cancel_reason <> ''))
);
CREATE INDEX idx_policies_asset
    ON insurance_policies(kind, starts_on, ends_on);
CREATE TABLE insurance_claims (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    policy_id INTEGER NOT NULL REFERENCES insurance_policies(id),
    incident_id INTEGER REFERENCES incidents(id),
    occurred_on TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    description TEXT NOT NULL,
    claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
    status TEXT NOT NULL DEFAULT 'reported'
        CHECK (status IN ('reported', 'approved', 'paid', 'rejected',
            'withdrawn')),
    approved_cents INTEGER CHECK (approved_cents IS NULL
        OR approved_cents > 0),
    payable_cents INTEGER CHECK (payable_cents IS NULL
        OR payable_cents >= 0),
    decided_on TEXT,
    decision_reason TEXT NOT NULL DEFAULT '',
    paid_on TEXT,
    paid_method TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (reported_on >= occurred_on),
    CHECK ((status IN ('approved', 'paid')) = (approved_cents IS NOT NULL
        AND payable_cents IS NOT NULL AND decided_on IS NOT NULL)),
    CHECK ((status = 'rejected') = (decided_on IS NOT NULL
        AND decision_reason <> '' AND approved_cents IS NULL)),
    CHECK ((status = 'paid') = (paid_on IS NOT NULL
        AND paid_method <> '')),
    CHECK (approved_cents IS NULL OR approved_cents <= claimed_cents)
);
CREATE INDEX idx_claims_policy ON insurance_claims(policy_id, status);
"""

_MIGRATION_42 = """
-- Station tenancies: lettable units, tenants on monthly rent in
-- advance against a deposit, rent periods invoiced once-only.
-- Invoice charge sources widen by the usual rebuild.
CREATE TABLE invoice_lines_new (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'charter_deposit',
            'charter_balance', 'charter_cancellation', 'group_deposit',
            'group_balance', 'group_cancellation', 'event_fee',
            'event_cancellation', 'hire_fee', 'hire_cancellation',
            'tenancy_rent', 'tenancy_dilapidations')),
    source_id INTEGER,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (amount_cents = quantity * unit_cents),
    CHECK ((source_type = 'manual') = (source_id IS NULL))
);
INSERT INTO invoice_lines_new SELECT * FROM invoice_lines;
DROP TABLE invoice_lines;
ALTER TABLE invoice_lines_new RENAME TO invoice_lines;
CREATE UNIQUE INDEX idx_invoice_lines_source
    ON invoice_lines(source_type, source_id) WHERE source_id IS NOT NULL;
CREATE TABLE station_units (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('cafe', 'shop', 'workshop',
        'office', 'storage', 'other')),
    area_sqm INTEGER NOT NULL CHECK (area_sqm > 0),
    status TEXT NOT NULL DEFAULT 'available'
        CHECK (status IN ('available', 'closed')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE tenancies (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    unit_id INTEGER NOT NULL REFERENCES station_units(id),
    tenant_id INTEGER NOT NULL REFERENCES customers(id),
    status TEXT NOT NULL DEFAULT 'reserved'
        CHECK (status IN ('reserved', 'active', 'ended', 'terminated')),
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    monthly_rent_cents INTEGER NOT NULL CHECK (monthly_rent_cents > 0),
    deposit_cents INTEGER NOT NULL DEFAULT 0 CHECK (deposit_cents >= 0),
    deposit_paid_on TEXT,
    deposit_method TEXT NOT NULL DEFAULT '',
    break_on TEXT,
    ended_on TEXT,
    end_reason TEXT NOT NULL DEFAULT '',
    dilapidations_cents INTEGER NOT NULL DEFAULT 0
        CHECK (dilapidations_cents >= 0),
    deposit_refund_cents INTEGER NOT NULL DEFAULT 0
        CHECK (deposit_refund_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on >= starts_on),
    CHECK (break_on IS NULL OR (break_on > starts_on
        AND break_on < ends_on)),
    CHECK (status <> 'active' OR deposit_paid_on IS NOT NULL),
    CHECK ((status IN ('ended', 'terminated')) = (ended_on IS NOT NULL
        AND end_reason <> ''))
);
CREATE INDEX idx_tenancies_unit ON tenancies(unit_id, starts_on);
CREATE TABLE tenancy_rent_periods (
    id INTEGER PRIMARY KEY,
    tenancy_id INTEGER NOT NULL REFERENCES tenancies(id),
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (period_end >= period_start),
    UNIQUE (tenancy_id, period_start)
);
CREATE INDEX idx_rent_periods ON tenancy_rent_periods(tenancy_id, period_start);
"""

_MIGRATION_43 = """
-- Crew medicals: examinations for safety-critical roles, the
-- latest one counting, with named restrictions or an unfit reason.
CREATE TABLE medical_exams (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN ('initial', 'periodic',
        'return_to_work')),
    examiner TEXT NOT NULL,
    examined_on TEXT NOT NULL,
    valid_months INTEGER NOT NULL CHECK (valid_months BETWEEN 1 AND 120),
    result TEXT NOT NULL CHECK (result IN ('fit',
        'fit_with_restrictions', 'unfit')),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((result = 'unfit') = (reason <> ''))
);
CREATE INDEX idx_medical_person ON medical_exams(person_id, examined_on);
CREATE TABLE medical_restrictions (
    exam_id INTEGER NOT NULL REFERENCES medical_exams(id),
    restriction TEXT NOT NULL CHECK (restriction IN ('glasses',
        'hearing_aid', 'no_lone_working', 'no_night_work',
        'no_footplate', 'light_duties')),
    PRIMARY KEY (exam_id, restriction)
);
"""

_MIGRATION_44 = """
-- Museum collection: accessioned artefacts, loans out with
-- condition reports, and condition checks.  Loan fees invoice
-- once-only, so invoice charge sources widen by the usual rebuild.
CREATE TABLE invoice_lines_new (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'charter_deposit',
            'charter_balance', 'charter_cancellation', 'group_deposit',
            'group_balance', 'group_cancellation', 'event_fee',
            'event_cancellation', 'hire_fee', 'hire_cancellation',
            'tenancy_rent', 'tenancy_dilapidations', 'artefact_loan')),
    source_id INTEGER,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (amount_cents = quantity * unit_cents),
    CHECK ((source_type = 'manual') = (source_id IS NULL))
);
INSERT INTO invoice_lines_new SELECT * FROM invoice_lines;
DROP TABLE invoice_lines;
ALTER TABLE invoice_lines_new RENAME TO invoice_lines;
CREATE UNIQUE INDEX idx_invoice_lines_source
    ON invoice_lines(source_type, source_id) WHERE source_id IS NOT NULL;
CREATE TABLE artefacts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    accession_no TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('locomotive_part',
        'signalling', 'ticket', 'document', 'photograph', 'uniform',
        'model', 'other')),
    ownership TEXT NOT NULL CHECK (ownership IN ('owned', 'loaned_in')),
    owner_name TEXT NOT NULL DEFAULT '',
    station_id INTEGER REFERENCES stations(id),
    acquired_on TEXT NOT NULL,
    condition TEXT NOT NULL CHECK (condition IN ('good', 'fair',
        'poor', 'conservation')),
    insured_value_cents INTEGER NOT NULL DEFAULT 0
        CHECK (insured_value_cents >= 0),
    status TEXT NOT NULL CHECK (status IN ('on_display', 'in_store',
        'on_loan_out', 'in_conservation', 'returned_to_owner',
        'deaccessioned', 'lost')),
    deaccession_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((ownership = 'loaned_in') = (owner_name <> '')),
    CHECK ((status = 'deaccessioned') = (deaccession_reason <> ''))
);
CREATE INDEX idx_artefacts_status ON artefacts(status, kind);
CREATE TABLE artefact_loans (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    artefact_id INTEGER NOT NULL REFERENCES artefacts(id),
    borrower TEXT NOT NULL,
    purpose TEXT NOT NULL,
    from_on TEXT NOT NULL,
    due_back_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('agreed', 'dispatched',
        'returned', 'cancelled')),
    condition_out TEXT NOT NULL CHECK (condition_out IN ('good',
        'fair', 'poor', 'conservation')),
    condition_in TEXT CHECK (condition_in IN ('good', 'fair', 'poor',
        'conservation')),
    fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
    customer_id INTEGER REFERENCES customers(id),
    returned_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (due_back_on > from_on),
    CHECK ((status = 'returned') = (returned_on IS NOT NULL
        AND condition_in IS NOT NULL)),
    CHECK (fee_cents = 0 OR customer_id IS NOT NULL)
);
CREATE INDEX idx_artefact_loans ON artefact_loans(artefact_id, status);
CREATE TABLE artefact_checks (
    id INTEGER PRIMARY KEY,
    artefact_id INTEGER NOT NULL REFERENCES artefacts(id),
    checked_on TEXT NOT NULL,
    condition TEXT NOT NULL CHECK (condition IN ('good', 'fair',
        'poor', 'conservation')),
    checker TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_artefact_checks ON artefact_checks(artefact_id, checked_on);
"""

_MIGRATION_45 = """
-- Station car parking: parks with a real bay split, permits sold
-- for fixed dates (fee invoiced once-only), and one stay per car
-- per day with exact payment and overstay hours.
CREATE TABLE invoice_lines_new (
    id INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL REFERENCES invoices(id),
    source_type TEXT NOT NULL DEFAULT 'manual'
        CHECK (source_type IN ('manual', 'charter_deposit',
            'charter_balance', 'charter_cancellation', 'group_deposit',
            'group_balance', 'group_cancellation', 'event_fee',
            'event_cancellation', 'hire_fee', 'hire_cancellation',
            'tenancy_rent', 'tenancy_dilapidations', 'artefact_loan',
            'parking_permit')),
    source_id INTEGER,
    description TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 1 CHECK (quantity >= 1),
    unit_cents INTEGER NOT NULL,
    amount_cents INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (amount_cents = quantity * unit_cents),
    CHECK ((source_type = 'manual') = (source_id IS NULL))
);
INSERT INTO invoice_lines_new SELECT * FROM invoice_lines;
DROP TABLE invoice_lines;
ALTER TABLE invoice_lines_new RENAME TO invoice_lines;
CREATE UNIQUE INDEX idx_invoice_lines_source
    ON invoice_lines(source_type, source_id) WHERE source_id IS NOT NULL;
CREATE TABLE car_parks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    name TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity >= 1),
    accessible_bays INTEGER NOT NULL DEFAULT 0
        CHECK (accessible_bays >= 0),
    ev_bays INTEGER NOT NULL DEFAULT 0 CHECK (ev_bays >= 0),
    daily_rate_cents INTEGER NOT NULL CHECK (daily_rate_cents >= 0),
    overstay_hourly_cents INTEGER NOT NULL DEFAULT 0
        CHECK (overstay_hourly_cents >= 0),
    max_stay_hours INTEGER NOT NULL DEFAULT 12
        CHECK (max_stay_hours BETWEEN 1 AND 24),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'closed')),
    created_at TEXT NOT NULL,
    CHECK (accessible_bays + ev_bays < capacity)
);
CREATE TABLE parking_permits (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    park_id INTEGER NOT NULL REFERENCES car_parks(id),
    vehicle_reg TEXT NOT NULL,
    holder TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('staff', 'volunteer',
        'member', 'season')),
    from_on TEXT NOT NULL,
    to_on TEXT NOT NULL,
    fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
    customer_id INTEGER REFERENCES customers(id),
    status TEXT NOT NULL CHECK (status IN ('active', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (to_on >= from_on),
    CHECK (fee_cents = 0 OR customer_id IS NOT NULL)
);
CREATE INDEX idx_parking_permits ON parking_permits(park_id, vehicle_reg);
CREATE TABLE parking_stays (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    park_id INTEGER NOT NULL REFERENCES car_parks(id),
    vehicle_reg TEXT NOT NULL,
    stay_date TEXT NOT NULL,
    bay_kind TEXT NOT NULL CHECK (bay_kind IN ('standard',
        'accessible', 'ev')),
    entered_minutes INTEGER NOT NULL
        CHECK (entered_minutes BETWEEN 0 AND 1439),
    left_minutes INTEGER CHECK (left_minutes BETWEEN 0 AND 1439),
    permit_code TEXT,
    status TEXT NOT NULL CHECK (status IN ('parked', 'left')),
    fee_cents INTEGER CHECK (fee_cents >= 0),
    overstay_hours INTEGER NOT NULL DEFAULT 0
        CHECK (overstay_hours >= 0),
    created_at TEXT NOT NULL,
    CHECK ((status = 'left') = (left_minutes IS NOT NULL
        AND fee_cents IS NOT NULL)),
    CHECK (left_minutes IS NULL OR left_minutes > entered_minutes)
);
CREATE INDEX idx_parking_stays ON parking_stays(park_id, stay_date, status);
CREATE UNIQUE INDEX idx_parking_stays_reg
    ON parking_stays(vehicle_reg) WHERE status = 'parked';
"""

_MIGRATION_46 = """
-- Disruption and recovery: an incident on the day (failed locomotive,
-- fallen tree, points failure) is declared against a section or a
-- station for a window, the live services it touches are assessed
-- one by one, and a recovery plan (cancel, short-turn at a loop,
-- retime, bus substitution) is applied to each affected service
-- exactly once.  Passenger announcements are logged against the
-- disruption so the information given out is part of the record.
CREATE TABLE disruptions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN ('locomotive_failure',
        'infrastructure', 'weather', 'trespass', 'points_failure',
        'level_crossing', 'crew_shortage', 'other')),
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    starts_on TEXT NOT NULL,
    starts_min INTEGER NOT NULL CHECK (starts_min BETWEEN 0 AND 1439),
    expected_clear_min INTEGER
        CHECK (expected_clear_min BETWEEN 0 AND 1439),
    cleared_min INTEGER CHECK (cleared_min BETWEEN 0 AND 1439),
    status TEXT NOT NULL CHECK (status IN ('declared', 'recovering',
        'cleared', 'stood_down')),
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((section_id IS NULL) <> (station_id IS NULL)),
    CHECK (expected_clear_min IS NULL
        OR expected_clear_min > starts_min),
    CHECK ((status = 'cleared') = (cleared_min IS NOT NULL)),
    CHECK (cleared_min IS NULL OR cleared_min > starts_min)
);
CREATE INDEX idx_disruptions_day ON disruptions(starts_on, status);
CREATE TABLE disruption_services (
    id INTEGER PRIMARY KEY,
    disruption_id INTEGER NOT NULL REFERENCES disruptions(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    impact TEXT NOT NULL CHECK (impact IN ('cancelled', 'delayed',
        'short_turned', 'retimed', 'bus_substituted', 'unaffected')),
    delay_minutes INTEGER NOT NULL DEFAULT 0
        CHECK (delay_minutes BETWEEN 0 AND 600),
    turn_station_id INTEGER REFERENCES stations(id),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (disruption_id, service_id),
    CHECK ((impact = 'delayed') = (delay_minutes > 0)),
    CHECK ((impact = 'short_turned') = (turn_station_id IS NOT NULL))
);
CREATE INDEX idx_disruption_services
    ON disruption_services(disruption_id, impact);
CREATE TABLE disruption_announcements (
    id INTEGER PRIMARY KEY,
    disruption_id INTEGER NOT NULL REFERENCES disruptions(id),
    announced_min INTEGER NOT NULL
        CHECK (announced_min BETWEEN 0 AND 1439),
    channel TEXT NOT NULL CHECK (channel IN ('station_pa',
        'on_train', 'website', 'social', 'poster')),
    message TEXT NOT NULL,
    next_update_min INTEGER CHECK (next_update_min BETWEEN 0 AND 1439),
    created_at TEXT NOT NULL,
    CHECK (next_update_min IS NULL OR next_update_min > announced_min)
);
CREATE INDEX idx_disruption_announcements
    ON disruption_announcements(disruption_id, announced_min);
"""

_MIGRATION_47 = """
-- Protected connections: a booked change of trains at one station.
-- The inbound must arrive where the outbound departs, with at
-- least the minimum change time in the timetable; on the day the
-- connection is checked against the inbound's actual running and
-- any disruption decision, and the outbound may be held up to a
-- stated maximum rather than strand the connecting passengers.
CREATE TABLE connection_protections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    inbound_service_id INTEGER NOT NULL REFERENCES services(id),
    outbound_service_id INTEGER NOT NULL REFERENCES services(id),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    min_change_minutes INTEGER NOT NULL DEFAULT 5
        CHECK (min_change_minutes BETWEEN 1 AND 60),
    hold_max_minutes INTEGER NOT NULL DEFAULT 10
        CHECK (hold_max_minutes BETWEEN 0 AND 30),
    status TEXT NOT NULL CHECK (status IN ('protected', 'held',
        'released', 'missed')),
    held_minutes INTEGER NOT NULL DEFAULT 0
        CHECK (held_minutes BETWEEN 0 AND 30),
    decision_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (inbound_service_id <> outbound_service_id),
    CHECK (status <> 'protected' OR held_minutes = 0),
    CHECK (status <> 'held' OR held_minutes > 0),
    CHECK (held_minutes <= hold_max_minutes)
);
CREATE UNIQUE INDEX idx_connection_pair
    ON connection_protections(inbound_service_id, outbound_service_id)
    WHERE status IN ('protected', 'held');
CREATE INDEX idx_connection_outbound
    ON connection_protections(outbound_service_id, status);
"""

_MIGRATION_48 = """
-- Operating-day readiness: one assessed sign-off per date, derived
-- from services, stock, crew, infrastructure, weather and notices.
-- Blockers cannot be accepted away; cautions can, by a named person
-- with a reason, and the acceptance survives re-assessment.
CREATE TABLE operating_days (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    day_date TEXT NOT NULL UNIQUE,
    duty_officer TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'assessed', 'signed_off', 'stood_down')),
    verdict TEXT NOT NULL DEFAULT '' CHECK (verdict IN
        ('', 'ready', 'ready_with_cautions', 'not_ready')),
    assessed_at TEXT,
    signed_off_by TEXT,
    signed_off_at TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'signed_off' OR signed_off_by IS NOT NULL),
    CHECK (status <> 'stood_down' OR note <> '')
);
CREATE TABLE readiness_checks (
    id INTEGER PRIMARY KEY,
    operating_day_id INTEGER NOT NULL REFERENCES operating_days(id),
    category TEXT NOT NULL CHECK (category IN
        ('services', 'stock', 'crew', 'infrastructure', 'weather',
         'notices', 'passengers')),
    severity TEXT NOT NULL CHECK (severity IN
        ('blocker', 'caution', 'info')),
    entity_kind TEXT NOT NULL,
    entity_ref TEXT NOT NULL,
    message TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'accepted')),
    accepted_by TEXT,
    accepted_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (severity <> 'blocker' OR status = 'open'),
    CHECK (status <> 'accepted' OR accepted_by IS NOT NULL),
    UNIQUE (operating_day_id, category, entity_ref, message)
);
CREATE INDEX idx_readiness_day
    ON readiness_checks(operating_day_id, severity, status);
"""

_MIGRATION_49 = """
-- Day-end financial close: expected lines derived from every money
-- book for one date, counted line by line, signed only when every
-- variance beyond tolerance is explained.  Reopening is audited.
CREATE TABLE day_closes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    close_date TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL CHECK (status IN ('open', 'counting', 'closed')),
    tolerance_cents INTEGER NOT NULL DEFAULT 500
        CHECK (tolerance_cents BETWEEN 0 AND 10000),
    opened_by TEXT NOT NULL,
    closed_by TEXT,
    closed_at TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'closed' OR closed_by IS NOT NULL)
);
CREATE TABLE close_lines (
    id INTEGER PRIMARY KEY,
    day_close_id INTEGER NOT NULL REFERENCES day_closes(id),
    source TEXT NOT NULL CHECK (source IN
        ('retail', 'retail_refunds', 'invoices', 'donations',
         'memberships', 'passes', 'catering', 'catering_refunds',
         'parking', 'vouchers')),
    method TEXT NOT NULL CHECK (method IN
        ('cash', 'card', 'bank', 'cheque', 'voucher', 'other')),
    expected_cents INTEGER NOT NULL,
    counted_cents INTEGER,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (day_close_id, source, method)
);
CREATE INDEX idx_close_lines_close ON close_lines(day_close_id, source);
"""

_MIGRATION_50 = """
-- Safety audit programme: scheduled audits by area with findings
-- whose corrective-action deadlines tighten with severity.  A
-- critical finding cannot be closed by its own owner, and an
-- audit's outcome is derived from what it found.
CREATE TABLE safety_audits (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    area TEXT NOT NULL CHECK (area IN
        ('operations', 'rolling_stock', 'infrastructure', 'crew',
         'passengers', 'finance')),
    scheduled_on TEXT NOT NULL,
    auditor_person_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'in_progress', 'completed', 'cancelled')),
    completed_on TEXT,
    outcome TEXT NOT NULL DEFAULT '' CHECK (outcome IN
        ('', 'satisfactory', 'improvements_required',
         'serious_concerns')),
    summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'completed' OR completed_on IS NOT NULL),
    CHECK (status <> 'completed' OR outcome <> '')
);
CREATE UNIQUE INDEX idx_audit_area_day ON safety_audits(area, scheduled_on)
    WHERE status IN ('planned', 'in_progress');
CREATE TABLE audit_findings (
    id INTEGER PRIMARY KEY,
    audit_id INTEGER NOT NULL REFERENCES safety_audits(id),
    title TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN
        ('minor', 'major', 'critical')),
    status TEXT NOT NULL CHECK (status IN
        ('open', 'action_agreed', 'closed')),
    evidence TEXT NOT NULL,
    action TEXT NOT NULL DEFAULT '',
    owner_person_id INTEGER REFERENCES people(id),
    due_on TEXT,
    incident_id INTEGER REFERENCES incidents(id),
    defect_id INTEGER REFERENCES defects(id),
    closed_on TEXT,
    closure_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'action_agreed'
        OR (owner_person_id IS NOT NULL AND due_on IS NOT NULL
            AND action <> '')),
    CHECK (status <> 'closed' OR closed_on IS NOT NULL)
);
CREATE INDEX idx_findings_due ON audit_findings(status, due_on, severity);
"""

_MIGRATION_51 = """
-- Controlled documents: owner, review interval and an audience by
-- crew role.  A version is drafted, approved by somebody other
-- than its author, then becomes the single current issue;
-- acknowledgement is per person per version, so a new issue
-- resets who owes a signature.
CREATE TABLE controlled_documents (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('rule_book', 'operating_instruction', 'safety_policy',
         'maintenance_manual', 'emergency_plan')),
    owner_person_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL CHECK (status IN ('active', 'withdrawn')),
    review_months INTEGER NOT NULL DEFAULT 12
        CHECK (review_months BETWEEN 1 AND 60),
    created_at TEXT NOT NULL
);
CREATE TABLE document_audiences (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES controlled_documents(id),
    role TEXT NOT NULL CHECK (role IN
        ('driver', 'fireman', 'guard', 'signalman', 'shunter',
         'ticket_inspector', 'station_master', 'fitter')),
    UNIQUE (document_id, role)
);
CREATE TABLE document_versions (
    id INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES controlled_documents(id),
    version_no INTEGER NOT NULL CHECK (version_no >= 1),
    summary TEXT NOT NULL,
    author_person_id INTEGER NOT NULL REFERENCES people(id),
    approver_person_id INTEGER REFERENCES people(id),
    approved_on TEXT,
    effective_on TEXT,
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'current', 'superseded')),
    created_at TEXT NOT NULL,
    UNIQUE (document_id, version_no),
    CHECK (approver_person_id IS NULL
        OR approver_person_id <> author_person_id),
    CHECK (status = 'draft' OR approver_person_id IS NOT NULL),
    CHECK (status = 'draft' OR effective_on IS NOT NULL)
);
CREATE UNIQUE INDEX idx_document_one_draft
    ON document_versions(document_id) WHERE status = 'draft';
CREATE UNIQUE INDEX idx_document_one_current
    ON document_versions(document_id) WHERE status = 'current';
CREATE TABLE document_acknowledgements (
    id INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES document_versions(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    acknowledged_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (version_id, person_id)
);
CREATE INDEX idx_document_acks_version
    ON document_acknowledgements(version_id, person_id);
"""


_MIGRATION_52 = """
-- Grant funding: an award pays a match share of eligible spend
-- inside its window.  Costs are gathered into period claims once
-- only; a rejected claim releases its costs, and payment never
-- exceeds what was claimed.
CREATE TABLE grant_awards (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    funder TEXT NOT NULL,
    title TEXT NOT NULL,
    purpose TEXT NOT NULL CHECK (purpose IN
        ('locomotive', 'rolling_stock', 'station', 'track',
         'museum', 'accessibility', 'general')),
    awarded_cents INTEGER NOT NULL CHECK (awarded_cents > 0),
    match_percent INTEGER NOT NULL
        CHECK (match_percent BETWEEN 1 AND 100),
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    appeal_id INTEGER REFERENCES appeals(id),
    status TEXT NOT NULL CHECK (status IN
        ('offered', 'active', 'completed', 'withdrawn')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on > starts_on)
);
CREATE TABLE grant_claims (
    id INTEGER PRIMARY KEY,
    grant_id INTEGER NOT NULL REFERENCES grant_awards(id),
    period_from TEXT NOT NULL,
    period_to TEXT NOT NULL,
    eligible_cents INTEGER NOT NULL CHECK (eligible_cents > 0),
    claimed_cents INTEGER NOT NULL CHECK (claimed_cents > 0),
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'submitted', 'paid', 'rejected')),
    submitted_on TEXT,
    paid_on TEXT,
    paid_cents INTEGER CHECK (paid_cents > 0),
    reference TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (period_to >= period_from),
    CHECK (claimed_cents <= eligible_cents),
    CHECK (status <> 'paid' OR paid_cents IS NOT NULL),
    CHECK (paid_cents IS NULL OR paid_cents <= claimed_cents)
);
CREATE TABLE grant_costs (
    id INTEGER PRIMARY KEY,
    grant_id INTEGER NOT NULL REFERENCES grant_awards(id),
    claim_id INTEGER REFERENCES grant_claims(id),
    spent_on TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('materials', 'contractors', 'transport', 'inspection',
         'professional_fees', 'other')),
    description TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    invoice_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_grant_costs_grant
    ON grant_costs(grant_id, claim_id, spent_on);
CREATE INDEX idx_grant_claims_status
    ON grant_claims(status, submitted_on);
"""


_MIGRATION_53 = """
-- Annual budgets: lines by cost centre, income against
-- expenditure, approved only within income plus an agreed
-- reserve.  Commitments encumber a line before money moves,
-- settling records the actual, and revisions keep old and new
-- figures with the reason.
CREATE TABLE budgets (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    period_from TEXT NOT NULL,
    period_to TEXT NOT NULL,
    reserve_cents INTEGER NOT NULL DEFAULT 0
        CHECK (reserve_cents >= 0),
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'approved', 'closed')),
    approved_by_person_id INTEGER REFERENCES people(id),
    approved_on TEXT,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (period_to > period_from),
    CHECK (status = 'draft' OR approved_by_person_id IS NOT NULL)
);
CREATE TABLE budget_lines (
    id INTEGER PRIMARY KEY,
    budget_id INTEGER NOT NULL REFERENCES budgets(id),
    cost_centre TEXT NOT NULL CHECK (cost_centre IN
        ('operations', 'rolling_stock', 'infrastructure',
         'commercial', 'museum', 'administration')),
    kind TEXT NOT NULL CHECK (kind IN ('income', 'expenditure')),
    name TEXT NOT NULL,
    planned_cents INTEGER NOT NULL CHECK (planned_cents >= 0),
    created_at TEXT NOT NULL,
    UNIQUE (budget_id, cost_centre, kind, name)
);
CREATE TABLE budget_entries (
    id INTEGER PRIMARY KEY,
    line_id INTEGER NOT NULL REFERENCES budget_lines(id),
    kind TEXT NOT NULL CHECK (kind IN ('commitment', 'actual')),
    entry_on TEXT NOT NULL,
    description TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    reference TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('open', 'settled', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (kind = 'commitment' OR status = 'settled')
);
CREATE INDEX idx_budget_entries_line
    ON budget_entries(line_id, kind, status);
CREATE TABLE budget_revisions (
    id INTEGER PRIMARY KEY,
    line_id INTEGER NOT NULL REFERENCES budget_lines(id),
    old_planned_cents INTEGER NOT NULL,
    new_planned_cents INTEGER NOT NULL,
    reason TEXT NOT NULL,
    revised_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (old_planned_cents <> new_planned_cents)
);
"""


_MIGRATION_54 = """
-- Gift Aid: donor declarations (member-linked or named, signed,
-- retrospective up to four years, cancellable) and reclaim claim
-- batches gathering eligible donations and membership payments.
-- A payment sits on one claim line ever, so it cannot be claimed
-- twice; rejecting a claim deletes its lines and releases them.
CREATE TABLE gift_aid_declarations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    member_id INTEGER REFERENCES members(id),
    donor_name TEXT NOT NULL,
    address TEXT NOT NULL,
    postcode TEXT NOT NULL,
    signed_on TEXT NOT NULL,
    covers_from TEXT NOT NULL,
    cancelled_on TEXT,
    status TEXT NOT NULL CHECK (status IN ('active', 'cancelled')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (covers_from <= signed_on),
    CHECK (status = 'active' OR cancelled_on IS NOT NULL),
    CHECK (cancelled_on IS NULL OR cancelled_on >= signed_on)
);
CREATE UNIQUE INDEX idx_gift_aid_declaration_member
    ON gift_aid_declarations(member_id)
    WHERE member_id IS NOT NULL AND status = 'active';
CREATE TABLE gift_aid_claims (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    period_from TEXT NOT NULL,
    period_to TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'submitted', 'paid', 'rejected')),
    eligible_cents INTEGER NOT NULL DEFAULT 0
        CHECK (eligible_cents >= 0),
    reclaim_cents INTEGER NOT NULL DEFAULT 0
        CHECK (reclaim_cents >= 0),
    submitted_on TEXT,
    paid_on TEXT,
    paid_cents INTEGER CHECK (paid_cents > 0),
    reference TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (period_to >= period_from),
    CHECK (reclaim_cents <= eligible_cents),
    CHECK (status <> 'paid' OR paid_cents IS NOT NULL),
    CHECK (paid_cents IS NULL OR paid_cents <= reclaim_cents)
);
CREATE TABLE gift_aid_claim_lines (
    id INTEGER PRIMARY KEY,
    claim_id INTEGER NOT NULL REFERENCES gift_aid_claims(id),
    declaration_id INTEGER NOT NULL
        REFERENCES gift_aid_declarations(id),
    source_kind TEXT NOT NULL CHECK (source_kind IN
        ('donation', 'member_payment')),
    donation_id INTEGER REFERENCES donations(id),
    member_payment_id INTEGER REFERENCES member_payments(id),
    on_date TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    reclaim_cents INTEGER NOT NULL CHECK (reclaim_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK ((donation_id IS NOT NULL) <> (member_payment_id IS NOT NULL)),
    CHECK (source_kind <> 'donation' OR donation_id IS NOT NULL),
    CHECK (source_kind <> 'member_payment'
        OR member_payment_id IS NOT NULL)
);
CREATE UNIQUE INDEX idx_gift_aid_line_donation
    ON gift_aid_claim_lines(donation_id) WHERE donation_id IS NOT NULL;
CREATE UNIQUE INDEX idx_gift_aid_line_payment
    ON gift_aid_claim_lines(member_payment_id)
    WHERE member_payment_id IS NOT NULL;
CREATE INDEX idx_gift_aid_lines_claim
    ON gift_aid_claim_lines(claim_id, on_date);
"""


_MIGRATION_55 = """
-- PPE and uniform: catalogue items with sizes, service life and
-- (for safety kit) an inspection interval; stock per size with a
-- movement book; issues to people with derived expiry and next
-- inspection; inspections that condemn on failure.
CREATE TABLE ppe_items (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('safety', 'uniform', 'tools')),
    sizes TEXT NOT NULL,
    unit_cost_cents INTEGER NOT NULL CHECK (unit_cost_cents >= 0),
    service_life_months INTEGER NOT NULL
        CHECK (service_life_months >= 1),
    inspection_months INTEGER CHECK (inspection_months >= 1),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL,
    CHECK (category <> 'safety' OR inspection_months IS NOT NULL),
    CHECK (inspection_months IS NULL
        OR inspection_months <= service_life_months)
);
CREATE TABLE ppe_stock (
    item_id INTEGER NOT NULL REFERENCES ppe_items(id),
    size TEXT NOT NULL,
    quantity INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    PRIMARY KEY (item_id, size)
);
CREATE TABLE ppe_movements (
    id INTEGER PRIMARY KEY,
    item_id INTEGER NOT NULL REFERENCES ppe_items(id),
    size TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('received', 'issued', 'returned')),
    quantity INTEGER NOT NULL CHECK (quantity <> 0),
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE ppe_issues (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    item_id INTEGER NOT NULL REFERENCES ppe_items(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    size TEXT NOT NULL,
    issued_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('issued', 'returned', 'replaced', 'condemned', 'lost')),
    closed_on TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    replaces_issue_id INTEGER REFERENCES ppe_issues(id),
    created_at TEXT NOT NULL,
    CHECK (status = 'issued' OR closed_on IS NOT NULL),
    CHECK (closed_on IS NULL OR closed_on >= issued_on)
);
CREATE UNIQUE INDEX idx_ppe_issue_held
    ON ppe_issues(item_id, person_id) WHERE status = 'issued';
CREATE TABLE ppe_inspections (
    id INTEGER PRIMARY KEY,
    issue_id INTEGER NOT NULL REFERENCES ppe_issues(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_ppe_inspections_issue
    ON ppe_inspections(issue_id, on_date);
"""


_MIGRATION_56 = """
-- Key and padlock register: locks at places (optionally a
-- station) with a copy cap and rekey cost, physical keys by
-- generation and stamped serial, issues to people with due
-- dates, holder verifications, and rekey events that supersede
-- a whole generation after a loss.
CREATE TABLE locks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('signal_box', 'shed', 'office', 'station_building',
         'cabinet', 'gate', 'other')),
    station_id INTEGER REFERENCES stations(id),
    max_copies INTEGER NOT NULL CHECK (max_copies >= 1),
    rekey_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (rekey_cost_cents >= 0),
    generation INTEGER NOT NULL DEFAULT 1 CHECK (generation >= 1),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL
);
CREATE TABLE keys (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    lock_id INTEGER NOT NULL REFERENCES locks(id),
    generation INTEGER NOT NULL CHECK (generation >= 1),
    serial TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('in_safe', 'issued', 'lost', 'destroyed', 'superseded')),
    cut_on TEXT NOT NULL,
    authorised_by_id INTEGER NOT NULL REFERENCES people(id),
    created_at TEXT NOT NULL,
    UNIQUE (lock_id, generation, serial)
);
CREATE TABLE key_issues (
    id INTEGER PRIMARY KEY,
    key_id INTEGER NOT NULL REFERENCES keys(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    issued_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    returned_on TEXT,
    status TEXT NOT NULL CHECK (status IN
        ('open', 'returned', 'lost', 'recalled')),
    purpose TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (due_on >= issued_on),
    CHECK (status = 'open' OR returned_on IS NOT NULL),
    CHECK (returned_on IS NULL OR returned_on >= issued_on)
);
CREATE UNIQUE INDEX idx_key_issue_open
    ON key_issues(key_id) WHERE status = 'open';
CREATE TABLE key_verifications (
    id INTEGER PRIMARY KEY,
    issue_id INTEGER NOT NULL REFERENCES key_issues(id),
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE rekey_events (
    id INTEGER PRIMARY KEY,
    lock_id INTEGER NOT NULL REFERENCES locks(id),
    from_generation INTEGER NOT NULL CHECK (from_generation >= 1),
    on_date TEXT NOT NULL,
    reason TEXT NOT NULL,
    cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_keys_lock ON keys(lock_id, generation, status);
"""


_MIGRATION_57 = """
-- Yard and shunting: sidings at stations with a kind, a capacity
-- in metres and an inspection book (a failed examination blocks
-- the road), placements recording where each vehicle/locomotive
-- stands and in what order, and planned shunt moves by a named
-- shunter whose completion needs a passed brake test.
CREATE TABLE sidings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('carriage', 'wagon', 'locomotive', 'mixed', 'headshunt')),
    capacity_m INTEGER NOT NULL CHECK (capacity_m BETWEEN 10 AND 2000),
    status TEXT NOT NULL CHECK (status IN ('active', 'blocked', 'closed')),
    created_at TEXT NOT NULL
);
CREATE TABLE siding_inspections (
    id INTEGER PRIMARY KEY,
    siding_id INTEGER NOT NULL REFERENCES sidings(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE siding_blocks (
    id INTEGER PRIMARY KEY,
    siding_id INTEGER NOT NULL REFERENCES sidings(id),
    blocked_on TEXT NOT NULL,
    reason TEXT NOT NULL,
    cleared_on TEXT,
    cleared_by_id INTEGER REFERENCES people(id),
    created_at TEXT NOT NULL,
    CHECK (cleared_on IS NULL OR cleared_on >= blocked_on)
);
CREATE TABLE siding_placements (
    id INTEGER PRIMARY KEY,
    siding_id INTEGER NOT NULL REFERENCES sidings(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    position INTEGER NOT NULL CHECK (position <> 0),
    status TEXT NOT NULL CHECK (status IN ('placed', 'removed')),
    placed_on TEXT NOT NULL,
    removed_on TEXT,
    placed_by_id INTEGER NOT NULL REFERENCES people(id),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((vehicle_id IS NULL) <> (locomotive_id IS NULL)),
    CHECK (status = 'placed' OR removed_on IS NOT NULL),
    CHECK (removed_on IS NULL OR removed_on >= placed_on)
);
CREATE UNIQUE INDEX idx_placement_vehicle
    ON siding_placements(vehicle_id)
    WHERE status = 'placed' AND vehicle_id IS NOT NULL;
CREATE UNIQUE INDEX idx_placement_locomotive
    ON siding_placements(locomotive_id)
    WHERE status = 'placed' AND locomotive_id IS NOT NULL;
CREATE UNIQUE INDEX idx_placement_position
    ON siding_placements(siding_id, position) WHERE status = 'placed';
CREATE TABLE shunt_moves (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    vehicle_id INTEGER REFERENCES vehicles(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    from_siding_id INTEGER REFERENCES sidings(id),
    to_siding_id INTEGER REFERENCES sidings(id),
    shunter_id INTEGER NOT NULL REFERENCES people(id),
    planned_on TEXT NOT NULL,
    planned_min INTEGER NOT NULL CHECK (planned_min BETWEEN 0 AND 1439),
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'completed', 'cancelled', 'failed')),
    completed_on TEXT,
    brake_test_passed INTEGER CHECK (brake_test_passed IN (0, 1)),
    reason TEXT NOT NULL DEFAULT '',
    outcome_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((vehicle_id IS NULL) <> (locomotive_id IS NULL)),
    CHECK (from_siding_id IS NOT NULL OR to_siding_id IS NOT NULL),
    CHECK (from_siding_id IS NULL OR to_siding_id IS NULL
        OR from_siding_id <> to_siding_id),
    CHECK (status <> 'completed' OR completed_on IS NOT NULL),
    CHECK (completed_on IS NULL OR completed_on >= planned_on)
);
CREATE INDEX idx_shunt_moves_status ON shunt_moves(status, planned_on);
CREATE INDEX idx_siding_inspections ON siding_inspections(siding_id, on_date);
"""


_MIGRATION_58 = """
-- Water columns and boiler-water treatment: columns at stations
-- with water, tank levels as movements, samples with a derived
-- verdict gating fills, treatment chemical deliveries/wastage,
-- and dosed locomotive fills optionally tied to a steaming.
CREATE TABLE water_columns (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    source TEXT NOT NULL CHECK (source IN
        ('mains', 'borehole', 'stream', 'tank')),
    flow_litres_per_min INTEGER NOT NULL
        CHECK (flow_litres_per_min BETWEEN 50 AND 5000),
    tank_capacity_litres INTEGER NOT NULL DEFAULT 0
        CHECK (tank_capacity_litres BETWEEN 0 AND 500000),
    dose_rate_ml_per_kl INTEGER NOT NULL DEFAULT 250
        CHECK (dose_rate_ml_per_kl BETWEEN 10 AND 5000),
    status TEXT NOT NULL CHECK (status IN
        ('active', 'out_of_service', 'decommissioned')),
    created_at TEXT NOT NULL,
    CHECK ((source = 'tank') = (tank_capacity_litres > 0))
);
CREATE TABLE water_samples (
    id INTEGER PRIMARY KEY,
    column_id INTEGER NOT NULL REFERENCES water_columns(id),
    sampled_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    hardness_mg_l INTEGER NOT NULL CHECK (hardness_mg_l BETWEEN 0 AND 2000),
    ph_tenths INTEGER NOT NULL CHECK (ph_tenths BETWEEN 0 AND 140),
    chloride_mg_l INTEGER NOT NULL CHECK (chloride_mg_l BETWEEN 0 AND 2000),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'warn', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE water_tank_movements (
    id INTEGER PRIMARY KEY,
    column_id INTEGER NOT NULL REFERENCES water_columns(id),
    litres INTEGER NOT NULL CHECK (litres <> 0),
    kind TEXT NOT NULL CHECK (kind IN ('refill', 'fill')),
    on_date TEXT NOT NULL,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'refill') = (litres > 0))
);
CREATE TABLE chemical_deliveries (
    id INTEGER PRIMARY KEY,
    quantity_ml INTEGER NOT NULL CHECK (quantity_ml > 0),
    cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
    supplier TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE chemical_wastage (
    id INTEGER PRIMARY KEY,
    quantity_ml INTEGER NOT NULL CHECK (quantity_ml > 0),
    reason TEXT NOT NULL,
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE water_fills (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    column_id INTEGER NOT NULL REFERENCES water_columns(id),
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    steaming_id INTEGER REFERENCES steamings(id),
    litres INTEGER NOT NULL CHECK (litres BETWEEN 100 AND 30000),
    dose_ml INTEGER NOT NULL CHECK (dose_ml > 0),
    on_date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE water_column_events (
    id INTEGER PRIMARY KEY,
    column_id INTEGER NOT NULL REFERENCES water_columns(id),
    status TEXT NOT NULL CHECK (status IN
        ('active', 'out_of_service', 'decommissioned')),
    reason TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_water_samples ON water_samples(column_id, on_date);
CREATE INDEX idx_water_fills_loco ON water_fills(locomotive_id, on_date);
"""

_MIGRATION_59 = """
-- Carriage cleaning and turnaround: jobs against a formation
-- (optionally tied to a service) with a window that must fit the
-- derived estimate, per-vehicle tasks snapshotted at scheduling,
-- failed tasks re-cleaned before sign-off, and quality-scored
-- inspection by somebody other than the lead.
CREATE TABLE cleaning_jobs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    formation_id INTEGER NOT NULL REFERENCES formations(id),
    service_id INTEGER REFERENCES services(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('turnaround', 'deep', 'interior', 'exterior')),
    scheduled_on TEXT NOT NULL,
    window_start_min INTEGER NOT NULL
        CHECK (window_start_min BETWEEN 0 AND 1439),
    window_end_min INTEGER NOT NULL
        CHECK (window_end_min BETWEEN 0 AND 1439),
    estimated_minutes INTEGER NOT NULL CHECK (estimated_minutes > 0),
    team_size INTEGER NOT NULL CHECK (team_size BETWEEN 1 AND 20),
    lead_id INTEGER NOT NULL REFERENCES people(id),
    inspector_id INTEGER REFERENCES people(id),
    status TEXT NOT NULL CHECK (status IN
        ('scheduled', 'in_progress', 'completed', 'failed', 'cancelled')),
    quality_score INTEGER CHECK (quality_score BETWEEN 1 AND 5),
    consumables_cents INTEGER NOT NULL DEFAULT 0
        CHECK (consumables_cents >= 0),
    completed_on TEXT,
    outcome_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (window_end_min > window_start_min),
    CHECK (status NOT IN ('completed', 'failed')
        OR (completed_on IS NOT NULL AND quality_score IS NOT NULL
            AND inspector_id IS NOT NULL)),
    CHECK (inspector_id IS NULL OR inspector_id <> lead_id)
);
CREATE TABLE cleaning_tasks (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES cleaning_jobs(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    status TEXT NOT NULL CHECK (status IN ('pending', 'done', 'failed')),
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    cleaned_by_id INTEGER REFERENCES people(id),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (job_id, vehicle_id)
);
CREATE INDEX idx_cleaning_jobs_formation
    ON cleaning_jobs(formation_id, scheduled_on, status);
"""

_MIGRATION_60 = """
-- Structures: bridges, tunnels, culverts and retaining walls on a
-- section or at a station, with axle/speed limits, watercourse and
-- scour risk, general/principal/scour exams (the structures
-- examiner role joins competencies by the usual rebuild), defects
-- whose severity derives due dates and traffic restrictions, and
-- remedial works whose completion closes the defect planned for.
CREATE TABLE competencies_new (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN ('driver', 'fireman', 'guard',
        'signalman', 'shunter', 'ticket_inspector', 'station_master',
        'fitter', 'structures_examiner')),
    assessed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    UNIQUE (person_id, role),
    CHECK (expires_on > assessed_on)
);
INSERT INTO competencies_new SELECT * FROM competencies;
DROP TABLE competencies;
ALTER TABLE competencies_new RENAME TO competencies;
CREATE INDEX idx_competencies_expiry ON competencies(expires_on);
CREATE TABLE structures (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('bridge', 'tunnel', 'culvert', 'retaining_wall', 'footbridge')),
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    milepost_m INTEGER NOT NULL CHECK (milepost_m >= 0),
    span_m INTEGER NOT NULL DEFAULT 0 CHECK (span_m >= 0),
    max_axle_kg INTEGER NOT NULL CHECK (max_axle_kg BETWEEN 1000 AND 100000),
    speed_cap_kmh INTEGER CHECK (speed_cap_kmh BETWEEN 5 AND 160),
    watercourse INTEGER NOT NULL DEFAULT 0 CHECK (watercourse IN (0, 1)),
    scour_risk TEXT NOT NULL DEFAULT 'none' CHECK (scour_risk IN
        ('none', 'low', 'medium', 'high')),
    built_year INTEGER CHECK (built_year BETWEEN 1700 AND 2100),
    status TEXT NOT NULL CHECK (status IN ('active', 'closed')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((section_id IS NULL) <> (station_id IS NULL)),
    CHECK ((watercourse = 1) = (scour_risk <> 'none')),
    CHECK (kind <> 'culvert' OR watercourse = 1)
);
CREATE TABLE structure_exams (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    structure_id INTEGER NOT NULL REFERENCES structures(id),
    examiner_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN ('general', 'principal', 'scour')),
    on_date TEXT NOT NULL,
    condition INTEGER NOT NULL CHECK (condition BETWEEN 1 AND 5),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'advisory', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE structure_defects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    structure_id INTEGER NOT NULL REFERENCES structures(id),
    exam_id INTEGER REFERENCES structure_exams(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    category TEXT NOT NULL CHECK (category IN
        ('scour', 'cracking', 'corrosion', 'movement', 'drainage',
         'parapet', 'masonry', 'other')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'closed')),
    closed_on TEXT,
    closed_by_id INTEGER REFERENCES people(id),
    remedial_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (due_on > reported_on),
    CHECK ((status = 'closed') = (closed_on IS NOT NULL)),
    CHECK (closed_on IS NULL OR closed_on >= reported_on)
);
CREATE TABLE structure_works (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    structure_id INTEGER NOT NULL REFERENCES structures(id),
    defect_id INTEGER REFERENCES structure_defects(id),
    lead_id INTEGER REFERENCES people(id),
    contractor TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL,
    planned_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('planned', 'completed', 'cancelled')),
    completed_on TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    outcome_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((lead_id IS NULL) <> (contractor = '')),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (completed_on IS NULL OR completed_on >= planned_on)
);
CREATE UNIQUE INDEX idx_structure_work_defect
    ON structure_works(defect_id)
    WHERE status = 'planned' AND defect_id IS NOT NULL;
CREATE INDEX idx_structure_exams ON structure_exams(structure_id, on_date);
CREATE INDEX idx_structure_defects
    ON structure_defects(structure_id, status, due_on);
"""

_MIGRATION_61 = """
-- Lineside vegetation: zones along a section that may not overlap
-- on the same side, surveys whose clearance/hazard verdict is
-- derived, and clearance works gated by nesting-season and
-- protected-species checks; a completed work leaves the zone
-- owing a re-survey before any infringement clears.
CREATE TABLE vegetation_zones (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    from_m INTEGER NOT NULL CHECK (from_m >= 0),
    to_m INTEGER NOT NULL CHECK (to_m > from_m),
    side TEXT NOT NULL CHECK (side IN ('up', 'down', 'both')),
    habitat TEXT NOT NULL CHECK (habitat IN
        ('lineside', 'embankment', 'cutting', 'woodland', 'hedgerow')),
    leaf_fall_risk TEXT NOT NULL CHECK (leaf_fall_risk IN
        ('low', 'medium', 'high')),
    protected_species INTEGER NOT NULL DEFAULT 0
        CHECK (protected_species IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE vegetation_surveys (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    zone_id INTEGER NOT NULL REFERENCES vegetation_zones(id),
    surveyor_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    clearance_mm INTEGER NOT NULL CHECK (clearance_mm BETWEEN 0 AND 100000),
    sighting_obstructed INTEGER NOT NULL DEFAULT 0
        CHECK (sighting_obstructed IN (0, 1)),
    hazardous_trees INTEGER NOT NULL DEFAULT 0
        CHECK (hazardous_trees BETWEEN 0 AND 1000),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'advisory', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE vegetation_works (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    zone_id INTEGER NOT NULL REFERENCES vegetation_zones(id),
    survey_id INTEGER REFERENCES vegetation_surveys(id),
    lead_id INTEGER REFERENCES people(id),
    contractor TEXT NOT NULL DEFAULT '',
    nesting_check_by_id INTEGER REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('clearance', 'flail', 'tree_fell', 'hedge_lay', 'leaf_clearance')),
    description TEXT NOT NULL,
    planned_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('planned', 'completed', 'cancelled')),
    completed_on TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    outcome_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((lead_id IS NULL) <> (contractor = '')),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (completed_on IS NULL OR completed_on >= planned_on)
);
CREATE INDEX idx_vegetation_surveys ON vegetation_surveys(zone_id, on_date);
CREATE INDEX idx_vegetation_zones ON vegetation_zones(section_id, from_m);
"""

_MIGRATION_62 = """
-- Signalling assets: boxes, frames, signals, points and track
-- circuits at a station or on a section, tested on a per-kind
-- clock by a signalling technician (the role joins competencies
-- by the usual rebuild; a signalman may test a signal).  A failed
-- test raises a fault at once; faults may tie to the incident or
-- disruption they caused, and reliance is derived from test
-- currency and open major/safety faults.
CREATE TABLE competencies_new (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN ('driver', 'fireman', 'guard',
        'signalman', 'shunter', 'ticket_inspector', 'station_master',
        'fitter', 'structures_examiner', 'signalling_technician')),
    assessed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    UNIQUE (person_id, role),
    CHECK (expires_on > assessed_on)
);
INSERT INTO competencies_new SELECT * FROM competencies;
DROP TABLE competencies;
ALTER TABLE competencies_new RENAME TO competencies;
CREATE INDEX idx_competencies_expiry ON competencies(expires_on);
CREATE TABLE signal_assets (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('signal_box', 'frame', 'semaphore_signal', 'colour_light',
         'points', 'track_circuit')),
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    milepost_m INTEGER NOT NULL CHECK (milepost_m >= 0),
    levers INTEGER NOT NULL DEFAULT 0 CHECK (levers BETWEEN 0 AND 200),
    installed_year INTEGER CHECK (installed_year BETWEEN 1800 AND 2100),
    status TEXT NOT NULL CHECK (status IN ('active', 'out_of_use', 'removed')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((station_id IS NULL) <> (section_id IS NULL)),
    CHECK (kind <> 'signal_box' OR station_id IS NOT NULL),
    CHECK ((kind IN ('signal_box', 'frame')) = (levers > 0))
);
CREATE TABLE signal_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    asset_id INTEGER NOT NULL REFERENCES signal_assets(id),
    tester_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result = 'pass' OR note <> '')
);
CREATE TABLE signal_faults (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    asset_id INTEGER NOT NULL REFERENCES signal_assets(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    incident_id INTEGER REFERENCES incidents(id),
    disruption_id INTEGER REFERENCES disruptions(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('lamp_failure', 'mechanical', 'electrical', 'wire_break',
         'track_circuit_failure', 'points_failure', 'other')),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'safety')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    reported_min INTEGER NOT NULL CHECK (reported_min BETWEEN 0 AND 1439),
    status TEXT NOT NULL CHECK (status IN ('open', 'restored')),
    restored_on TEXT,
    restored_min INTEGER CHECK (restored_min BETWEEN 0 AND 1439),
    restored_by_id INTEGER REFERENCES people(id),
    restoration_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'restored') = (restored_on IS NOT NULL)),
    CHECK (restored_on IS NULL OR restored_on >= reported_on)
);
CREATE INDEX idx_signal_tests ON signal_tests(asset_id, on_date);
CREATE INDEX idx_signal_faults ON signal_faults(asset_id, status);
"""

_MIGRATION_63 = """
-- Earthworks: embankments, cuttings and rock faces on a section,
-- one slope per stretch of ground per side.  Inspections measure
-- movement, cracking, waterlogging and burrows and derive the
-- verdict; a failure raises a defect at once.  Defect severity
-- derives its due date and the section restriction, and remedial
-- works close the defect they were planned for.
CREATE TABLE slopes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('embankment', 'cutting', 'rock_face')),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    from_m INTEGER NOT NULL CHECK (from_m >= 0),
    to_m INTEGER NOT NULL CHECK (to_m > from_m),
    side TEXT NOT NULL CHECK (side IN ('up', 'down')),
    height_cm INTEGER NOT NULL CHECK (height_cm BETWEEN 50 AND 10000),
    angle_deg INTEGER NOT NULL CHECK (angle_deg BETWEEN 5 AND 90),
    material TEXT NOT NULL CHECK (material IN
        ('clay', 'sand', 'chalk', 'rock', 'ash', 'mixed')),
    drainage TEXT NOT NULL CHECK (drainage IN ('good', 'poor', 'none')),
    status TEXT NOT NULL CHECK (status IN ('active', 'monitored', 'closed')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (kind <> 'rock_face' OR (angle_deg >= 45 AND material = 'rock')),
    CHECK (kind <> 'embankment' OR angle_deg <= 45)
);
CREATE TABLE slope_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    slope_id INTEGER NOT NULL REFERENCES slopes(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN ('routine', 'principal', 'post_storm')),
    on_date TEXT NOT NULL,
    movement_mm INTEGER NOT NULL DEFAULT 0 CHECK (movement_mm >= 0),
    cracking INTEGER NOT NULL DEFAULT 0 CHECK (cracking IN (0, 1)),
    waterlogged INTEGER NOT NULL DEFAULT 0 CHECK (waterlogged IN (0, 1)),
    burrows INTEGER NOT NULL DEFAULT 0 CHECK (burrows >= 0),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'advisory', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (verdict <> 'fail' OR note <> '')
);
CREATE TABLE slope_defects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    slope_id INTEGER NOT NULL REFERENCES slopes(id),
    inspection_id INTEGER REFERENCES slope_inspections(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('slip', 'crack', 'erosion', 'washout', 'burrow', 'tree_throw',
         'rockfall', 'other')),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'remedied')),
    remedied_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK ((status = 'remedied') = (remedied_on IS NOT NULL))
);
CREATE TABLE slope_works (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    slope_id INTEGER NOT NULL REFERENCES slopes(id),
    defect_id INTEGER NOT NULL REFERENCES slope_defects(id),
    lead_id INTEGER REFERENCES people(id),
    contractor TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN
        ('regrade', 'drainage', 'soil_nails', 'rock_bolts', 'netting',
         'burrow_fill', 'revegetation', 'other')),
    description TEXT NOT NULL,
    planned_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('planned', 'completed', 'cancelled')),
    completed_on TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    outcome_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((lead_id IS NULL) <> (contractor = '')),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (completed_on IS NULL OR completed_on >= planned_on)
);
CREATE INDEX idx_slope_inspections ON slope_inspections(slope_id, on_date);
CREATE INDEX idx_slope_defects ON slope_defects(slope_id, status);
CREATE INDEX idx_slopes ON slopes(section_id, side, from_m);
"""

_MIGRATION_64 = """
-- Boundary fencing: runs on a section side or around a station,
-- walked on a clock set by what lies beyond them.  Inspections
-- count gaps and broken posts and derive the verdict, a failure
-- raising a breach at once; breaches close in two stages,
-- temporary then permanent, and renewal is planned by the metre.
CREATE TABLE boundary_runs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('post_and_wire', 'stock_fence', 'palisade', 'chain_link',
         'hedge', 'wall')),
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    from_m INTEGER CHECK (from_m >= 0),
    to_m INTEGER CHECK (to_m > from_m),
    side TEXT CHECK (side IN ('up', 'down')),
    length_m INTEGER NOT NULL CHECK (length_m > 0),
    height_cm INTEGER NOT NULL CHECK (height_cm BETWEEN 30 AND 400),
    has_gate INTEGER NOT NULL DEFAULT 0 CHECK (has_gate IN (0, 1)),
    livestock_adjacent INTEGER NOT NULL DEFAULT 0
        CHECK (livestock_adjacent IN (0, 1)),
    public_footpath INTEGER NOT NULL DEFAULT 0
        CHECK (public_footpath IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('active', 'removed')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((section_id IS NULL) <> (station_id IS NULL)),
    CHECK (section_id IS NULL OR (from_m IS NOT NULL AND side IS NOT NULL)),
    CHECK (station_id IS NULL OR from_m IS NULL),
    CHECK (kind <> 'stock_fence' OR livestock_adjacent = 1)
);
CREATE TABLE boundary_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES boundary_runs(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    gaps INTEGER NOT NULL DEFAULT 0 CHECK (gaps >= 0),
    broken_posts INTEGER NOT NULL DEFAULT 0 CHECK (broken_posts >= 0),
    gate_secure INTEGER NOT NULL DEFAULT 1 CHECK (gate_secure IN (0, 1)),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'advisory', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (verdict <> 'fail' OR note <> '')
);
CREATE TABLE boundary_breaches (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES boundary_runs(id),
    incident_id INTEGER REFERENCES incidents(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('gap', 'gate_open', 'fallen_tree', 'vandalism',
         'livestock_escape', 'trespass_damage', 'other')),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('open', 'temporarily_repaired', 'repaired')),
    temporary_repair_on TEXT,
    temporary_repair_by_id INTEGER REFERENCES people(id),
    temporary_repair_note TEXT NOT NULL DEFAULT '',
    repaired_on TEXT,
    repaired_by_id INTEGER REFERENCES people(id),
    repair_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (repair_cost_cents >= 0),
    repair_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK ((status = 'repaired') = (repaired_on IS NOT NULL)),
    CHECK (status = 'open' OR temporary_repair_on IS NOT NULL
           OR status = 'repaired')
);
CREATE TABLE boundary_renewals (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES boundary_runs(id),
    lead_id INTEGER REFERENCES people(id),
    contractor TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN
        ('renewal', 'repair', 'gate_replacement', 'hedge_laying', 'other')),
    metres INTEGER NOT NULL CHECK (metres > 0),
    description TEXT NOT NULL,
    planned_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('planned', 'completed', 'cancelled')),
    completed_on TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    outcome_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((lead_id IS NULL) <> (contractor = '')),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (completed_on IS NULL OR completed_on >= planned_on)
);
CREATE INDEX idx_boundary_inspections ON boundary_inspections(run_id, on_date);
CREATE INDEX idx_boundary_breaches ON boundary_breaches(run_id, status);
CREATE INDEX idx_boundary_runs ON boundary_runs(section_id, side, from_m);
"""

_MIGRATION_65 = """
-- The permanent way book: track lengths on a section between
-- mileposts, walked on a clock set by rail, sleepers and age.
-- Inspections measure gauge, twist, broken sleepers and head wear
-- and derive the verdict, a failure raising a defect at once;
-- defect severity derives the section restriction, and works
-- counted in metres or sleepers close the defect they were
-- planned for and leave the length owing a re-inspection.
CREATE TABLE track_lengths (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    from_m INTEGER NOT NULL CHECK (from_m >= 0),
    to_m INTEGER NOT NULL CHECK (to_m > from_m),
    rail_profile TEXT NOT NULL CHECK (rail_profile IN
        ('bs75r', 'bs80a', 'bs95r', 'bs113a', 'uic54', 'uic60')),
    joints TEXT NOT NULL CHECK (joints IN ('jointed', 'welded')),
    sleepers TEXT NOT NULL CHECK (sleepers IN
        ('timber', 'concrete', 'steel', 'composite')),
    ballast TEXT NOT NULL CHECK (ballast IN
        ('clean', 'fouled', 'ash', 'earth')),
    installed_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'lifted')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (installed_on <= registered_on)
);
CREATE TABLE track_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    length_id INTEGER NOT NULL REFERENCES track_lengths(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    gauge_mm INTEGER NOT NULL CHECK (gauge_mm BETWEEN 1400 AND 1500),
    twist_mm INTEGER NOT NULL DEFAULT 0 CHECK (twist_mm >= 0),
    broken_sleepers INTEGER NOT NULL DEFAULT 0
        CHECK (broken_sleepers >= 0),
    head_wear_mm INTEGER NOT NULL DEFAULT 0 CHECK (head_wear_mm >= 0),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'advisory', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (verdict <> 'fail' OR note <> '')
);
CREATE TABLE track_defects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    length_id INTEGER NOT NULL REFERENCES track_lengths(id),
    inspection_id INTEGER REFERENCES track_inspections(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('broken_rail', 'rail_crack', 'gauge_wide', 'gauge_tight',
         'twist', 'dipped_joint', 'sleeper_rot', 'ballast_fouling',
         'other')),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'remedied')),
    remedied_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK (kind <> 'broken_rail' OR severity = 'critical'),
    CHECK ((status = 'remedied') = (remedied_on IS NOT NULL))
);
CREATE TABLE track_works (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    length_id INTEGER NOT NULL REFERENCES track_lengths(id),
    defect_id INTEGER REFERENCES track_defects(id),
    lead_id INTEGER REFERENCES people(id),
    contractor TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN
        ('rerail', 'resleeper', 'tamp', 'ballast_clean', 'joint_weld',
         'gauge_correct', 'other')),
    metres INTEGER NOT NULL DEFAULT 0 CHECK (metres >= 0),
    sleepers INTEGER NOT NULL DEFAULT 0 CHECK (sleepers >= 0),
    description TEXT NOT NULL,
    planned_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('planned', 'completed', 'cancelled')),
    completed_on TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    outcome_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((lead_id IS NULL) <> (contractor = '')),
    CHECK ((kind = 'resleeper') = (sleepers > 0)),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (completed_on IS NULL OR completed_on >= planned_on)
);
CREATE INDEX idx_track_inspections ON track_inspections(length_id, on_date);
CREATE INDEX idx_track_defects ON track_defects(length_id, status);
CREATE INDEX idx_track_lengths ON track_lengths(section_id, from_m);
"""

_MIGRATION_66 = """
-- Fire safety: equipment standing at a station, on a locomotive
-- or in a vehicle, each kind on its own routine and service
-- clocks.  A failed check raises a defect at once, a discharge
-- takes an extinguisher out of use until a service check passes
-- it back, and station drills derive their verdict from who got
-- out and how long it took.
CREATE TABLE fire_equipment (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('extinguisher_water', 'extinguisher_foam', 'extinguisher_co2',
         'extinguisher_dry_powder', 'extinguisher_wet_chemical',
         'alarm_point', 'emergency_light', 'hose_reel', 'fire_blanket',
         'sand_bucket')),
    station_id INTEGER REFERENCES stations(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    location_note TEXT NOT NULL DEFAULT '',
    capacity TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('active', 'discharged', 'withdrawn')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((station_id IS NOT NULL) + (locomotive_id IS NOT NULL)
        + (vehicle_id IS NOT NULL) = 1),
    CHECK (locomotive_id IS NULL OR kind NOT IN
        ('extinguisher_water', 'extinguisher_foam',
         'extinguisher_wet_chemical')),
    CHECK (kind <> 'hose_reel' OR station_id IS NOT NULL)
);
CREATE TABLE fire_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    equipment_id INTEGER NOT NULL REFERENCES fire_equipment(id),
    kind TEXT NOT NULL CHECK (kind IN ('routine', 'service')),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    checked_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result <> 'fail' OR note <> '')
);
CREATE TABLE fire_discharges (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    equipment_id INTEGER NOT NULL REFERENCES fire_equipment(id),
    reason TEXT NOT NULL CHECK (reason IN
        ('fire', 'training', 'accidental', 'fault')),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    note TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE fire_defects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    equipment_id INTEGER NOT NULL REFERENCES fire_equipment(id),
    check_id INTEGER REFERENCES fire_checks(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'remedied')),
    remedied_on TEXT,
    remedied_by_id INTEGER REFERENCES people(id),
    remedy_note TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK ((status = 'remedied') = (remedied_on IS NOT NULL))
);
CREATE TABLE fire_drills (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    scenario TEXT NOT NULL CHECK (scenario IN
        ('station_building', 'train_at_platform', 'loco_shed',
         'cafe_kitchen', 'workshop', 'other')),
    led_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    people_present INTEGER NOT NULL CHECK (people_present > 0),
    people_evacuated INTEGER NOT NULL
        CHECK (people_evacuated BETWEEN 0 AND people_present),
    evacuation_minutes INTEGER NOT NULL CHECK (evacuation_minutes >= 0),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'advisory', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (verdict <> 'fail' OR note <> '')
);
CREATE INDEX idx_fire_checks ON fire_checks(equipment_id, kind, on_date);
CREATE INDEX idx_fire_defects ON fire_defects(equipment_id, status);
CREATE INDEX idx_fire_drills ON fire_drills(station_id, on_date);
"""

_MIGRATION_67 = """
CREATE TABLE waste_streams (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('general', 'recycling', 'glass', 'metal', 'wood', 'green',
         'food', 'ash', 'oil', 'batteries', 'electrical', 'hazardous')),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    container TEXT NOT NULL CHECK (container IN
        ('skip', 'bin', 'drum', 'tank', 'cage', 'bay')),
    capacity_kg INTEGER NOT NULL CHECK (capacity_kg > 0),
    max_storage_days INTEGER NOT NULL CHECK (max_storage_days > 0),
    status TEXT NOT NULL CHECK (status IN ('active', 'closed')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (category NOT IN ('oil', 'batteries', 'hazardous')
        OR container IN ('drum', 'tank', 'cage'))
);
CREATE TABLE waste_carriers (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    licence_no TEXT NOT NULL,
    licence_expires TEXT NOT NULL,
    hazardous_licensed INTEGER NOT NULL DEFAULT 0
        CHECK (hazardous_licensed IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('active', 'suspended', 'closed')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE waste_deposits (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    stream_id INTEGER NOT NULL REFERENCES waste_streams(id),
    kg INTEGER NOT NULL CHECK (kg > 0),
    deposited_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    source_note TEXT NOT NULL DEFAULT '',
    contaminated INTEGER NOT NULL DEFAULT 0 CHECK (contaminated IN (0, 1)),
    created_at TEXT NOT NULL,
    CHECK (contaminated = 0 OR source_note <> '')
);
CREATE TABLE waste_collections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    stream_id INTEGER NOT NULL REFERENCES waste_streams(id),
    carrier_id INTEGER NOT NULL REFERENCES waste_carriers(id),
    kg INTEGER NOT NULL CHECK (kg > 0),
    on_date TEXT NOT NULL,
    consignment_note TEXT NOT NULL DEFAULT '',
    destination TEXT NOT NULL,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    ticket_ref TEXT NOT NULL DEFAULT '',
    contaminated INTEGER NOT NULL DEFAULT 0 CHECK (contaminated IN (0, 1)),
    created_at TEXT NOT NULL
);
CREATE INDEX idx_waste_deposits ON waste_deposits(stream_id, on_date);
CREATE INDEX idx_waste_collections ON waste_collections(stream_id, on_date);
"""

_MIGRATION_68 = """
CREATE TABLE radio_sets (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('handset', 'base', 'mobile', 'repeater')),
    station_id INTEGER REFERENCES stations(id),
    channel INTEGER NOT NULL DEFAULT 1 CHECK (channel BETWEEN 1 AND 16),
    serial TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('in_service', 'faulty', 'withdrawn')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (kind NOT IN ('base', 'repeater') OR station_id IS NOT NULL)
);
CREATE TABLE radio_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    set_id INTEGER NOT NULL REFERENCES radio_sets(id),
    checked_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    signal_bars INTEGER CHECK (signal_bars BETWEEN 0 AND 5),
    battery_percent INTEGER CHECK (battery_percent BETWEEN 0 AND 100),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result = 'pass' OR note <> ''),
    CHECK (result <> 'pass' OR signal_bars IS NULL OR signal_bars > 0)
);
CREATE TABLE radio_faults (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    set_id INTEGER NOT NULL REFERENCES radio_sets(id),
    check_id INTEGER REFERENCES radio_checks(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'remedied')),
    remedied_on TEXT,
    remedied_by_id INTEGER REFERENCES people(id),
    remedy_note TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK ((status = 'remedied') = (remedied_on IS NOT NULL))
);
CREATE TABLE radio_issues (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    set_id INTEGER NOT NULL REFERENCES radio_sets(id),
    holder_id INTEGER NOT NULL REFERENCES people(id),
    out_on TEXT NOT NULL,
    returned_on TEXT,
    condition_in TEXT CHECK (condition_in IN
        ('good', 'damaged', 'flat_battery')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (returned_on IS NULL OR returned_on >= out_on),
    CHECK ((returned_on IS NULL) = (condition_in IS NULL))
);
CREATE TABLE radio_coverage (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    set_id INTEGER REFERENCES radio_sets(id),
    tested_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    signal_bars INTEGER NOT NULL CHECK (signal_bars BETWEEN 0 AND 5),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (signal_bars > 1 OR note <> '')
);
CREATE INDEX idx_radio_checks ON radio_checks(set_id, on_date);
CREATE INDEX idx_radio_faults ON radio_faults(set_id, status);
CREATE INDEX idx_radio_issues ON radio_issues(set_id, returned_on);
CREATE INDEX idx_radio_coverage ON radio_coverage(section_id, on_date);
"""

_MIGRATION_69 = """
CREATE TABLE turntables (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN ('turntable', 'traverser')),
    drive TEXT NOT NULL CHECK (drive IN ('manual', 'vacuum', 'electric')),
    deck_length_mm INTEGER NOT NULL
        CHECK (deck_length_mm BETWEEN 3000 AND 40000),
    capacity_kg INTEGER NOT NULL
        CHECK (capacity_kg BETWEEN 5000 AND 300000),
    built_year INTEGER CHECK (built_year BETWEEN 1800 AND 2100),
    status TEXT NOT NULL CHECK (status IN
        ('in_service', 'out_of_service', 'withdrawn')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE turntable_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    table_id INTEGER NOT NULL REFERENCES turntables(id),
    inspected_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    verdict TEXT NOT NULL
        CHECK (verdict IN ('pass', 'pass_with_defects', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (verdict = 'pass' OR note <> '')
);
CREATE TABLE turntable_defects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    table_id INTEGER NOT NULL REFERENCES turntables(id),
    inspection_id INTEGER REFERENCES turntable_inspections(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'remedied')),
    remedied_on TEXT,
    remedied_by_id INTEGER REFERENCES people(id),
    remedy_note TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK ((status = 'remedied') = (remedied_on IS NOT NULL))
);
CREATE TABLE turntable_lockouts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    table_id INTEGER NOT NULL REFERENCES turntables(id),
    locked_by_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL,
    starts_on TEXT NOT NULL,
    ends_on TEXT,
    released_on TEXT,
    released_by_id INTEGER REFERENCES people(id),
    created_at TEXT NOT NULL,
    CHECK (ends_on IS NULL OR ends_on >= starts_on),
    CHECK (released_on IS NULL OR released_on >= starts_on),
    CHECK ((released_on IS NULL) = (released_by_id IS NULL))
);
CREATE TABLE turntable_movements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    table_id INTEGER NOT NULL REFERENCES turntables(id),
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    operator_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    loco_length_mm INTEGER NOT NULL
        CHECK (loco_length_mm BETWEEN 2000 AND 40000),
    loco_weight_kg INTEGER NOT NULL CHECK (loco_weight_kg > 0),
    clearance_mm INTEGER NOT NULL CHECK (clearance_mm >= 0),
    turned_degrees INTEGER NOT NULL
        CHECK (turned_degrees BETWEEN 1 AND 360),
    wind_kmh INTEGER CHECK (wind_kmh BETWEEN 0 AND 200),
    from_road TEXT NOT NULL DEFAULT '',
    to_road TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (clearance_mm >= 300 OR note <> '')
);
CREATE INDEX idx_turntable_inspections
    ON turntable_inspections(table_id, on_date);
CREATE INDEX idx_turntable_defects ON turntable_defects(table_id, status);
CREATE INDEX idx_turntable_lockouts
    ON turntable_lockouts(table_id, starts_on);
CREATE INDEX idx_turntable_movements
    ON turntable_movements(table_id, on_date);
"""

_MIGRATION_70 = """
CREATE TABLE lifting_equipment (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('mobile_crane', 'gantry', 'jib_crane', 'chain_block',
         'sling', 'shackle')),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    swl_kg INTEGER NOT NULL CHECK (swl_kg BETWEEN 10 AND 200000),
    rated_radius_m INTEGER CHECK (rated_radius_m BETWEEN 1 AND 100),
    max_radius_m INTEGER CHECK (max_radius_m BETWEEN 1 AND 100),
    serial TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('in_service', 'faulty', 'withdrawn')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((kind IN ('mobile_crane', 'jib_crane'))
        = (rated_radius_m IS NOT NULL AND max_radius_m IS NOT NULL)),
    CHECK (max_radius_m IS NULL OR rated_radius_m IS NULL
        OR max_radius_m >= rated_radius_m)
);
CREATE TABLE lifting_exams (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    equipment_id INTEGER NOT NULL REFERENCES lifting_equipment(id),
    examined_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result = 'pass' OR note <> '')
);
CREATE TABLE lifting_defects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    equipment_id INTEGER NOT NULL REFERENCES lifting_equipment(id),
    exam_id INTEGER REFERENCES lifting_exams(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'remedied')),
    remedied_on TEXT,
    remedied_by_id INTEGER REFERENCES people(id),
    remedy_note TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK ((status = 'remedied') = (remedied_on IS NOT NULL))
);
CREATE TABLE lifting_lifts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    equipment_id INTEGER NOT NULL REFERENCES lifting_equipment(id),
    second_equipment_id INTEGER REFERENCES lifting_equipment(id),
    load_description TEXT NOT NULL,
    load_kg INTEGER NOT NULL CHECK (load_kg BETWEEN 1 AND 200000),
    radius_m INTEGER CHECK (radius_m BETWEEN 1 AND 100),
    derated_swl_kg INTEGER NOT NULL CHECK (derated_swl_kg > 0),
    second_derated_swl_kg INTEGER CHECK (second_derated_swl_kg > 0),
    plan_ref TEXT NOT NULL DEFAULT '',
    appointed_person_id INTEGER NOT NULL REFERENCES people(id),
    operator_id INTEGER NOT NULL REFERENCES people(id),
    planned_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'completed', 'aborted', 'cancelled')),
    outcome_on TEXT,
    outcome_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (appointed_person_id <> operator_id),
    CHECK (second_equipment_id IS NULL
        OR second_equipment_id <> equipment_id),
    CHECK ((second_equipment_id IS NULL)
        = (second_derated_swl_kg IS NULL)),
    CHECK (second_equipment_id IS NULL OR plan_ref <> ''),
    CHECK (load_kg <= 5000 OR plan_ref <> ''),
    CHECK ((status IN ('completed', 'aborted', 'cancelled'))
        = (outcome_on IS NOT NULL)),
    CHECK (status NOT IN ('aborted', 'cancelled')
        OR outcome_reason <> ''),
    CHECK (outcome_on IS NULL OR outcome_on >= planned_on)
);
CREATE INDEX idx_lifting_exams ON lifting_exams(equipment_id, on_date);
CREATE INDEX idx_lifting_defects ON lifting_defects(equipment_id, status);
CREATE INDEX idx_lifting_lifts ON lifting_lifts(equipment_id, planned_on);
CREATE INDEX idx_lifting_lifts_status ON lifting_lifts(status, planned_on);
"""

_MIGRATION_71 = """
CREATE TABLE lamps (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('tail', 'head', 'signal', 'hand', 'platform')),
    power TEXT NOT NULL CHECK (power IN ('oil', 'electric')),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    status TEXT NOT NULL CHECK (status IN
        ('in_service', 'out_of_service', 'withdrawn')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE lamp_services (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    lamp_id INTEGER NOT NULL REFERENCES lamps(id),
    serviced_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    fuel_level_ml INTEGER CHECK (fuel_level_ml BETWEEN 0 AND 1500),
    battery_percent INTEGER CHECK (battery_percent BETWEEN 0 AND 100),
    wick_trimmed INTEGER NOT NULL DEFAULT 0 CHECK (wick_trimmed IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result = 'pass' OR note <> ''),
    CHECK (fuel_level_ml IS NULL OR battery_percent IS NULL)
);
CREATE TABLE lamp_defects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    lamp_id INTEGER NOT NULL REFERENCES lamps(id),
    service_id INTEGER REFERENCES lamp_services(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    severity TEXT NOT NULL CHECK (severity IN ('minor', 'major', 'critical')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('open', 'remedied')),
    remedied_on TEXT,
    remedied_by_id INTEGER REFERENCES people(id),
    remedy_note TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK ((status = 'remedied') = (remedied_on IS NOT NULL))
);
CREATE TABLE lamp_issues (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    lamp_id INTEGER NOT NULL REFERENCES lamps(id),
    holder_id INTEGER NOT NULL REFERENCES people(id),
    service_id INTEGER REFERENCES services(id),
    fuel_ml INTEGER NOT NULL DEFAULT 0 CHECK (fuel_ml >= 0),
    out_on TEXT NOT NULL,
    returned_on TEXT,
    condition_in TEXT CHECK (condition_in IN
        ('good', 'damaged', 'empty', 'flat_battery')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (returned_on IS NULL OR returned_on >= out_on),
    CHECK ((returned_on IS NULL) = (condition_in IS NULL))
);
CREATE TABLE lamp_fuel_ledger (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN ('delivery', 'issue')),
    delta_ml INTEGER NOT NULL CHECK (delta_ml <> 0),
    lamp_issue_id INTEGER REFERENCES lamp_issues(id),
    recorded_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (kind <> 'delivery' OR delta_ml > 0),
    CHECK (kind <> 'issue' OR delta_ml < 0),
    CHECK ((kind = 'issue') = (lamp_issue_id IS NOT NULL))
);
CREATE INDEX idx_lamp_services ON lamp_services(lamp_id, on_date);
CREATE INDEX idx_lamp_defects ON lamp_defects(lamp_id, status);
CREATE INDEX idx_lamp_issues ON lamp_issues(lamp_id, returned_on);
CREATE INDEX idx_lamp_issues_service ON lamp_issues(service_id, returned_on);
CREATE INDEX idx_lamp_fuel_ledger ON lamp_fuel_ledger(station_id, on_date);
"""

_MIGRATION_72 = """
CREATE TABLE film_shoots (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    company TEXT NOT NULL,
    customer_id INTEGER REFERENCES customers(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('feature', 'drama', 'commercial', 'documentary', 'stills',
         'music_video')),
    status TEXT NOT NULL CHECK (status IN
        ('enquiry', 'recce', 'quoted', 'confirmed', 'shooting',
         'wrapped', 'invoiced', 'closed', 'cancelled')),
    enquiry_on TEXT NOT NULL,
    quote_cents INTEGER CHECK (quote_cents > 0),
    agreed_cents INTEGER CHECK (agreed_cents > 0),
    deposit_percent INTEGER NOT NULL DEFAULT 25
        CHECK (deposit_percent BETWEEN 0 AND 100),
    insurance_ref TEXT NOT NULL DEFAULT '',
    risk_assessment_approved INTEGER NOT NULL DEFAULT 0
        CHECK (risk_assessment_approved IN (0, 1)),
    cancelled_on TEXT,
    cancellation_fee_cents INTEGER
        CHECK (cancellation_fee_cents >= 0),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status NOT IN ('quoted', 'confirmed', 'shooting', 'wrapped',
        'invoiced') OR quote_cents IS NOT NULL),
    CHECK (status NOT IN ('confirmed', 'shooting', 'wrapped',
        'invoiced') OR agreed_cents IS NOT NULL),
    CHECK (status <> 'cancelled' OR cancelled_on IS NOT NULL),
    CHECK (cancelled_on IS NULL OR cancellation_fee_cents IS NOT NULL)
);
CREATE TABLE film_locations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    shoot_id INTEGER NOT NULL REFERENCES film_shoots(id),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    on_date TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 1 AND 1440),
    exclusive INTEGER NOT NULL DEFAULT 0 CHECK (exclusive IN (0, 1)),
    note TEXT NOT NULL DEFAULT '',
    actual_start_min INTEGER CHECK (actual_start_min BETWEEN 0 AND 1439),
    actual_end_min INTEGER CHECK (actual_end_min BETWEEN 1 AND 1440),
    wrap_note TEXT NOT NULL DEFAULT '',
    reported_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (end_min > start_min),
    CHECK ((reported_on IS NULL) = (actual_start_min IS NULL)),
    CHECK ((reported_on IS NULL) = (actual_end_min IS NULL)),
    CHECK (actual_end_min IS NULL OR actual_end_min > actual_start_min)
);
CREATE TABLE film_requirements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    shoot_id INTEGER NOT NULL REFERENCES film_shoots(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('locomotive', 'carriages', 'station_dressing', 'catering',
         'parking', 'night_shoot')),
    detail TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('requested', 'agreed', 'declined')),
    created_at TEXT NOT NULL,
    UNIQUE (shoot_id, kind)
);
CREATE TABLE film_recces (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    shoot_id INTEGER NOT NULL REFERENCES film_shoots(id),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    outcome TEXT NOT NULL CHECK (outcome IN
        ('suitable', 'unsuitable', 'conditional')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (outcome <> 'conditional' OR note <> '')
);
CREATE TABLE film_payments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    shoot_id INTEGER NOT NULL REFERENCES film_shoots(id),
    kind TEXT NOT NULL CHECK (kind IN ('deposit', 'balance', 'refund')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    on_date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_film_shoots_status ON film_shoots(status, enquiry_on);
CREATE INDEX idx_film_locations_shoot ON film_locations(shoot_id, on_date);
CREATE INDEX idx_film_locations_station
    ON film_locations(station_id, on_date);
CREATE INDEX idx_film_requirements ON film_requirements(shoot_id, status);
CREATE INDEX idx_film_recces ON film_recces(shoot_id, on_date);
CREATE INDEX idx_film_payments ON film_payments(shoot_id, on_date);
"""

_MIGRATION_73 = """
CREATE TABLE education_programmes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    band TEXT NOT NULL CHECK (band IN
        ('early_years', 'primary', 'secondary', 'post16',
         'adult_learning')),
    capacity_pupils INTEGER NOT NULL
        CHECK (capacity_pupils BETWEEN 1 AND 500),
    duration_minutes INTEGER NOT NULL
        CHECK (duration_minutes BETWEEN 30 AND 600),
    price_per_pupil_cents INTEGER NOT NULL
        CHECK (price_per_pupil_cents BETWEEN 0 AND 100000),
    extra_adult_cents INTEGER NOT NULL DEFAULT 500
        CHECK (extra_adult_cents BETWEEN 0 AND 100000),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    requires_train INTEGER NOT NULL DEFAULT 0
        CHECK (requires_train IN (0, 1)),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL
);
CREATE TABLE education_visits (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    programme_id INTEGER NOT NULL REFERENCES education_programmes(id),
    customer_id INTEGER REFERENCES customers(id),
    school_name TEXT NOT NULL,
    visit_on TEXT NOT NULL,
    pupils INTEGER NOT NULL CHECK (pupils BETWEEN 1 AND 1000),
    adults INTEGER NOT NULL CHECK (adults BETWEEN 0 AND 200),
    lead_teacher TEXT NOT NULL DEFAULT '',
    safeguarding_lead_id INTEGER REFERENCES people(id),
    risk_sent_on TEXT,
    risk_ack_on TEXT,
    deposit_waived INTEGER NOT NULL DEFAULT 0
        CHECK (deposit_waived IN (0, 1)),
    waiver_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('enquiry', 'provisional', 'confirmed', 'completed',
         'cancelled', 'no_show')),
    retained_cents INTEGER CHECK (retained_cents >= 0),
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (risk_ack_on IS NULL OR risk_sent_on IS NOT NULL),
    CHECK (risk_ack_on IS NULL OR risk_ack_on >= risk_sent_on),
    CHECK (risk_sent_on IS NULL OR risk_sent_on <= visit_on),
    CHECK (risk_ack_on IS NULL OR risk_ack_on <= visit_on),
    CHECK ((deposit_waived = 1) = (waiver_reason <> '')),
    CHECK ((status IN ('cancelled', 'no_show'))
        = (retained_cents IS NOT NULL)),
    CHECK ((status IN ('cancelled', 'no_show'))
        = (cancelled_on IS NOT NULL))
);
CREATE TABLE education_payments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    visit_id INTEGER NOT NULL REFERENCES education_visits(id),
    kind TEXT NOT NULL CHECK (kind IN ('deposit', 'balance', 'refund')),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 10000000),
    method TEXT NOT NULL CHECK (method IN
        ('cash', 'card', 'bank', 'cheque')),
    reference TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (kind <> 'refund' OR reason <> '')
);
CREATE TABLE education_sessions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    visit_id INTEGER NOT NULL REFERENCES education_visits(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('arrival', 'station_tour', 'train_ride', 'workshop',
         'lunch', 'talk')),
    title TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    duration_minutes INTEGER NOT NULL
        CHECK (duration_minutes BETWEEN 5 AND 480),
    station_id INTEGER REFERENCES stations(id),
    facilitator_id INTEGER REFERENCES people(id),
    room_name TEXT NOT NULL DEFAULT '',
    room_capacity INTEGER CHECK (room_capacity BETWEEN 1 AND 1000),
    status TEXT NOT NULL CHECK (status IN ('active', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (start_min + duration_minutes <= 1440),
    CHECK (kind <> 'lunch' OR room_capacity IS NOT NULL)
);
CREATE TABLE education_feedback (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    visit_id INTEGER NOT NULL UNIQUE REFERENCES education_visits(id),
    rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
    would_return INTEGER NOT NULL CHECK (would_return IN (0, 1)),
    teacher_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_education_visits_programme
    ON education_visits(programme_id, visit_on);
CREATE INDEX idx_education_visits_status
    ON education_visits(status, visit_on);
CREATE INDEX idx_education_payments_visit
    ON education_payments(visit_id, on_date);
CREATE INDEX idx_education_sessions_visit
    ON education_sessions(visit_id, start_min);
CREATE INDEX idx_education_sessions_facilitator
    ON education_sessions(facilitator_id, status);
"""

_MIGRATION_74 = """
CREATE TABLE energy_meters (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    utility TEXT NOT NULL CHECK (utility IN
        ('electricity', 'gas', 'water')),
    serial TEXT NOT NULL,
    unit TEXT NOT NULL CHECK (unit IN ('kwh', 'm3')),
    tariff_cents_per_unit INTEGER NOT NULL
        CHECK (tariff_cents_per_unit BETWEEN 0 AND 100000),
    standing_charge_cents_per_day INTEGER NOT NULL
        CHECK (standing_charge_cents_per_day BETWEEN 0 AND 100000),
    dial_digits INTEGER CHECK (dial_digits BETWEEN 3 AND 8),
    is_submeter INTEGER NOT NULL DEFAULT 0
        CHECK (is_submeter IN (0, 1)),
    parent_meter_id INTEGER REFERENCES energy_meters(id),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    installed_on TEXT NOT NULL,
    retired_on TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (utility, serial),
    CHECK ((utility = 'water') = (unit = 'm3')),
    CHECK (is_submeter = 1 OR parent_meter_id IS NULL),
    CHECK (parent_meter_id IS NULL OR parent_meter_id <> id),
    CHECK ((status = 'retired') = (retired_on IS NOT NULL)),
    CHECK (retired_on IS NULL OR retired_on >= installed_on)
);
CREATE TABLE energy_readings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    meter_id INTEGER NOT NULL REFERENCES energy_meters(id),
    read_on TEXT NOT NULL,
    value_units INTEGER NOT NULL
        CHECK (value_units BETWEEN 0 AND 99999999),
    estimated INTEGER NOT NULL DEFAULT 0
        CHECK (estimated IN (0, 1)),
    consumption_units INTEGER CHECK (consumption_units >= 0),
    days INTEGER CHECK (days >= 1),
    cost_cents INTEGER CHECK (cost_cents >= 0),
    rollover INTEGER NOT NULL DEFAULT 0
        CHECK (rollover IN (0, 1)),
    created_at TEXT NOT NULL,
    UNIQUE (meter_id, read_on),
    CHECK ((consumption_units IS NULL) = (days IS NULL)),
    CHECK ((consumption_units IS NULL) = (cost_cents IS NULL)),
    CHECK (rollover = 0 OR consumption_units IS NOT NULL)
);
CREATE TABLE energy_bills (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    meter_id INTEGER NOT NULL REFERENCES energy_meters(id),
    period_from TEXT NOT NULL,
    period_to TEXT NOT NULL,
    due_on TEXT NOT NULL,
    units_billed INTEGER NOT NULL
        CHECK (units_billed BETWEEN 0 AND 10000000),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 0 AND 100000000),
    status TEXT NOT NULL CHECK (status IN
        ('issued', 'queried', 'paid')),
    variance_explanation TEXT NOT NULL DEFAULT '',
    paid_on TEXT,
    paid_amount_cents INTEGER
        CHECK (paid_amount_cents BETWEEN 0 AND 100000000),
    created_at TEXT NOT NULL,
    CHECK (period_from < period_to),
    CHECK (due_on >= period_from),
    CHECK ((status = 'paid') = (paid_on IS NOT NULL)),
    CHECK ((status = 'paid') = (paid_amount_cents IS NOT NULL))
);
CREATE TABLE energy_arrays (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    name TEXT NOT NULL,
    capacity_watts INTEGER NOT NULL
        CHECK (capacity_watts BETWEEN 100 AND 1000000),
    installed_on TEXT NOT NULL,
    export_percent INTEGER NOT NULL
        CHECK (export_percent BETWEEN 0 AND 100),
    export_rate_cents_per_kwh INTEGER NOT NULL
        CHECK (export_rate_cents_per_kwh BETWEEN 0 AND 100000),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    retired_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status = 'retired') = (retired_on IS NOT NULL)),
    CHECK (retired_on IS NULL OR retired_on >= installed_on)
);
CREATE TABLE energy_generation (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    array_id INTEGER NOT NULL REFERENCES energy_arrays(id),
    read_on TEXT NOT NULL,
    cumulative_kwh INTEGER NOT NULL
        CHECK (cumulative_kwh BETWEEN 0 AND 99999999),
    generated_kwh INTEGER CHECK (generated_kwh >= 0),
    days INTEGER CHECK (days >= 1),
    exported_kwh INTEGER CHECK (exported_kwh >= 0),
    self_use_kwh INTEGER CHECK (self_use_kwh >= 0),
    income_cents INTEGER CHECK (income_cents >= 0),
    expected_kwh INTEGER CHECK (expected_kwh >= 0),
    performance_percent INTEGER CHECK (performance_percent >= 0),
    created_at TEXT NOT NULL,
    UNIQUE (array_id, read_on),
    CHECK ((generated_kwh IS NULL) = (days IS NULL)),
    CHECK ((generated_kwh IS NULL) = (exported_kwh IS NULL)),
    CHECK ((generated_kwh IS NULL) = (self_use_kwh IS NULL)),
    CHECK ((generated_kwh IS NULL) = (income_cents IS NULL)),
    CHECK ((generated_kwh IS NULL) = (expected_kwh IS NULL)),
    CHECK (generated_kwh IS NULL
        OR exported_kwh + self_use_kwh = generated_kwh)
);
CREATE TABLE energy_carbon_factors (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    utility TEXT NOT NULL CHECK (utility IN
        ('electricity', 'gas', 'water')),
    grams_per_unit INTEGER NOT NULL
        CHECK (grams_per_unit BETWEEN 0 AND 100000),
    effective_from TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (utility, effective_from)
);
CREATE TABLE energy_projects (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    meter_id INTEGER REFERENCES energy_meters(id),
    utility TEXT NOT NULL CHECK (utility IN
        ('electricity', 'gas', 'water')),
    kind TEXT NOT NULL CHECK (kind IN
        ('led', 'insulation', 'heat_pump', 'draught')),
    title TEXT NOT NULL,
    cost_cents INTEGER NOT NULL
        CHECK (cost_cents BETWEEN 0 AND 100000000),
    expected_annual_saving_units INTEGER NOT NULL
        CHECK (expected_annual_saving_units BETWEEN 0 AND 10000000),
    expected_annual_saving_cents INTEGER NOT NULL
        CHECK (expected_annual_saving_cents BETWEEN 0 AND 100000000),
    status TEXT NOT NULL CHECK (status IN
        ('proposed', 'approved', 'installed', 'verified')),
    approved_on TEXT,
    installed_on TEXT,
    verified_on TEXT,
    verified_saving_percent INTEGER
        CHECK (verified_saving_percent BETWEEN -1000 AND 1000),
    verified_annual_saving_cents INTEGER
        CHECK (verified_annual_saving_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK ((status = 'proposed') = (approved_on IS NULL)),
    CHECK ((status IN ('installed', 'verified'))
        = (installed_on IS NOT NULL)),
    CHECK ((status = 'verified') = (verified_on IS NOT NULL)),
    CHECK ((status = 'verified')
        = (verified_saving_percent IS NOT NULL)),
    CHECK ((status = 'verified')
        = (verified_annual_saving_cents IS NOT NULL)),
    CHECK (approved_on IS NULL OR installed_on IS NULL
        OR installed_on >= approved_on),
    CHECK (installed_on IS NULL OR verified_on IS NULL
        OR verified_on >= installed_on)
);
CREATE INDEX idx_energy_meters_station
    ON energy_meters(station_id, utility, status);
CREATE INDEX idx_energy_readings_meter
    ON energy_readings(meter_id, read_on);
CREATE INDEX idx_energy_bills_meter
    ON energy_bills(meter_id, period_from);
CREATE INDEX idx_energy_bills_status
    ON energy_bills(status, due_on);
CREATE INDEX idx_energy_arrays_station
    ON energy_arrays(station_id, status);
CREATE INDEX idx_energy_generation_array
    ON energy_generation(array_id, read_on);
CREATE INDEX idx_energy_carbon_factors_utility
    ON energy_carbon_factors(utility, effective_from);
CREATE INDEX idx_energy_projects_station
    ON energy_projects(station_id, status);
"""

_MIGRATION_75 = """
CREATE TABLE ecology_sites (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    habitat_type TEXT NOT NULL CHECK (habitat_type IN
        ('woodland', 'wetland', 'grassland', 'hedgerow', 'pond',
         'embankment')),
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    area_sqm INTEGER NOT NULL
        CHECK (area_sqm BETWEEN 1 AND 1000000),
    condition_score INTEGER
        CHECK (condition_score BETWEEN 0 AND 100),
    management_review_on TEXT,
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (station_id IS NOT NULL OR section_id IS NOT NULL)
);
CREATE TABLE ecology_records (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL REFERENCES ecology_sites(id),
    species_name TEXT NOT NULL,
    protected_class TEXT NOT NULL CHECK (protected_class IN
        ('schedule1', 'bats', 'great_crested_newt', 'badger',
         'nesting_birds', 'none')),
    individual_count INTEGER NOT NULL
        CHECK (individual_count BETWEEN 1 AND 100000),
    observed_on TEXT NOT NULL,
    observer_id INTEGER REFERENCES people(id),
    evidence_kind TEXT NOT NULL CHECK (evidence_kind IN
        ('sighting', 'call', 'droppings', 'tracks', 'nest', 'roost',
         'egg', 'photo')),
    breeding_evidence INTEGER NOT NULL DEFAULT 0
        CHECK (breeding_evidence IN (0, 1)),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (breeding_evidence = 0
        OR evidence_kind IN ('sighting', 'nest', 'roost', 'egg'))
);
CREATE TABLE ecology_licences (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    authority TEXT NOT NULL,
    reference TEXT NOT NULL,
    protected_class TEXT NOT NULL CHECK (protected_class IN
        ('schedule1', 'bats', 'great_crested_newt', 'badger',
         'nesting_birds')),
    site_id INTEGER REFERENCES ecology_sites(id),
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    conditions TEXT NOT NULL DEFAULT '',
    fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (fee_cents BETWEEN 0 AND 10000000),
    status TEXT NOT NULL CHECK (status IN ('active', 'revoked')),
    revoked_on TEXT,
    revoke_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (valid_to >= valid_from),
    CHECK ((status = 'revoked') = (revoked_on IS NOT NULL)),
    CHECK ((status = 'revoked') = (revoke_reason <> '')),
    UNIQUE (authority, reference)
);
CREATE TABLE ecology_mitigations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL REFERENCES ecology_sites(id),
    licence_id INTEGER REFERENCES ecology_licences(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('nest_box', 'bat_box', 'pond_creation', 'hedge_planting',
         'fencing', 'signage')),
    title TEXT NOT NULL,
    planned_on TEXT NOT NULL,
    completed_on TEXT,
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'completed', 'cancelled')),
    estimated_cost_cents INTEGER NOT NULL
        CHECK (estimated_cost_cents BETWEEN 0 AND 100000000),
    actual_cost_cents INTEGER
        CHECK (actual_cost_cents BETWEEN 0 AND 100000000),
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK ((status = 'completed') = (actual_cost_cents IS NOT NULL)),
    CHECK ((status = 'cancelled') = (cancel_reason <> ''))
);
CREATE TABLE ecology_surveys (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL REFERENCES ecology_sites(id),
    surveyed_on TEXT NOT NULL,
    condition_score INTEGER NOT NULL
        CHECK (condition_score BETWEEN 0 AND 100),
    surveyor_id INTEGER REFERENCES people(id),
    method TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (site_id, surveyed_on)
);
CREATE TABLE ecology_invasive_stands (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    site_id INTEGER NOT NULL REFERENCES ecology_sites(id),
    invasive_species TEXT NOT NULL CHECK (invasive_species IN
        ('japanese_knotweed', 'himalayan_balsam', 'rhododendron',
         'giant_hogweed')),
    area_sqm INTEGER NOT NULL
        CHECK (area_sqm BETWEEN 1 AND 1000000),
    discovered_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'eradicated')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE ecology_invasive_treatments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    stand_id INTEGER NOT NULL REFERENCES ecology_invasive_stands(id),
    treated_on TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN
        ('herbicide', 'cutting', 'digging', 'burning', 'grazing',
         'covering')),
    cost_cents INTEGER NOT NULL
        CHECK (cost_cents BETWEEN 0 AND 100000000),
    contractor TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE ecology_invasive_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    stand_id INTEGER NOT NULL REFERENCES ecology_invasive_stands(id),
    checked_on TEXT NOT NULL,
    present INTEGER NOT NULL CHECK (present IN (0, 1)),
    area_sqm INTEGER NOT NULL DEFAULT 0
        CHECK (area_sqm BETWEEN 0 AND 1000000),
    checker_id INTEGER REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((present = 1) = (area_sqm > 0)),
    UNIQUE (stand_id, checked_on)
);
CREATE INDEX idx_ecology_sites_habitat
    ON ecology_sites(habitat_type, status);
CREATE INDEX idx_ecology_records_site
    ON ecology_records(site_id, protected_class, observed_on);
CREATE INDEX idx_ecology_licences_class
    ON ecology_licences(protected_class, status, valid_to);
CREATE INDEX idx_ecology_mitigations_site
    ON ecology_mitigations(site_id, status, planned_on);
CREATE INDEX idx_ecology_mitigations_licence
    ON ecology_mitigations(licence_id, status);
CREATE INDEX idx_ecology_surveys_site
    ON ecology_surveys(site_id, surveyed_on);
CREATE INDEX idx_ecology_stands_site
    ON ecology_invasive_stands(site_id, status);
CREATE INDEX idx_ecology_treatments_stand
    ON ecology_invasive_treatments(stand_id, treated_on);
CREATE INDEX idx_ecology_checks_stand
    ON ecology_invasive_checks(stand_id, checked_on);
"""

_MIGRATION_76 = """
CREATE TABLE archives_locations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    building TEXT NOT NULL,
    room TEXT NOT NULL DEFAULT '',
    station_id INTEGER REFERENCES stations(id),
    env_class TEXT NOT NULL CHECK (env_class IN
        ('controlled', 'standard', 'uncontrolled', 'cold_store')),
    capacity_items INTEGER NOT NULL
        CHECK (capacity_items BETWEEN 1 AND 100000),
    temp_min_tenths_c INTEGER NOT NULL
        CHECK (temp_min_tenths_c BETWEEN -200 AND 600),
    temp_max_tenths_c INTEGER NOT NULL
        CHECK (temp_max_tenths_c BETWEEN -200 AND 600),
    humidity_min_pct INTEGER NOT NULL
        CHECK (humidity_min_pct BETWEEN 0 AND 100),
    humidity_max_pct INTEGER NOT NULL
        CHECK (humidity_max_pct BETWEEN 0 AND 100),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL,
    CHECK (temp_min_tenths_c <= temp_max_tenths_c),
    CHECK (humidity_min_pct <= humidity_max_pct)
);
CREATE TABLE archives_items (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('document', 'photo', 'object', 'textile', 'artwork',
         'audio')),
    donor_customer_id INTEGER REFERENCES customers(id),
    donor_name TEXT NOT NULL DEFAULT '',
    provenance TEXT NOT NULL DEFAULT '',
    condition TEXT NOT NULL CHECK (condition IN
        ('excellent', 'good', 'fair', 'poor', 'fragile')),
    valuation_cents INTEGER NOT NULL DEFAULT 0
        CHECK (valuation_cents BETWEEN 0 AND 1000000000),
    location_id INTEGER NOT NULL REFERENCES archives_locations(id),
    status TEXT NOT NULL CHECK (status IN
        ('accessioned', 'catalogued', 'on_display', 'on_loan',
         'in_conservation', 'withdrawn', 'deaccessioned')),
    status_reason TEXT NOT NULL DEFAULT '',
    acquired_on TEXT NOT NULL,
    digitised INTEGER NOT NULL DEFAULT 0 CHECK (digitised IN (0, 1)),
    created_at TEXT NOT NULL,
    CHECK (status <> 'withdrawn' OR status_reason <> ''),
    CHECK (status <> 'deaccessioned' OR status_reason <> '')
);
CREATE TABLE archives_treatments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    item_id INTEGER NOT NULL REFERENCES archives_items(id),
    conservator_id INTEGER REFERENCES people(id),
    title TEXT NOT NULL,
    method TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'in_progress', 'completed', 'cancelled')),
    planned_on TEXT NOT NULL,
    started_on TEXT,
    completed_on TEXT,
    prior_status TEXT CHECK (prior_status IN
        ('accessioned', 'catalogued', 'withdrawn')),
    estimated_cents INTEGER NOT NULL DEFAULT 0
        CHECK (estimated_cents BETWEEN 0 AND 100000000),
    condition_before TEXT CHECK (condition_before IN
        ('excellent', 'good', 'fair', 'poor', 'fragile')),
    condition_after TEXT CHECK (condition_after IN
        ('excellent', 'good', 'fair', 'poor', 'fragile')),
    notes TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status NOT IN ('in_progress', 'completed')
        OR started_on IS NOT NULL),
    CHECK (started_on IS NULL
        OR status IN ('in_progress', 'completed', 'cancelled')),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK ((status = 'completed') = (condition_after IS NOT NULL)),
    CHECK (started_on IS NULL OR prior_status IS NOT NULL),
    CHECK (condition_before IS NULL OR started_on IS NOT NULL),
    CHECK (completed_on IS NULL OR completed_on >= started_on),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE TABLE archives_treatment_costs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    treatment_id INTEGER NOT NULL REFERENCES archives_treatments(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('labour', 'materials', 'external')),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 100000000),
    reference TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE archives_loans (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    borrower_name TEXT NOT NULL,
    borrower_customer_id INTEGER REFERENCES customers(id),
    purpose TEXT NOT NULL DEFAULT '',
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    insurance_cover_cents INTEGER NOT NULL DEFAULT 0
        CHECK (insurance_cover_cents BETWEEN 0 AND 10000000000),
    required_insurance_cents INTEGER
        CHECK (required_insurance_cents >= 0),
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'agreed', 'dispatched', 'returned', 'cancelled')),
    dispatched_on TEXT,
    returned_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on >= starts_on),
    CHECK ((status IN ('dispatched', 'returned'))
        = (dispatched_on IS NOT NULL)),
    CHECK ((status = 'returned') = (returned_on IS NOT NULL)),
    CHECK (returned_on IS NULL OR returned_on >= dispatched_on),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (required_insurance_cents IS NULL
        OR status IN ('agreed', 'dispatched', 'returned', 'cancelled'))
);
CREATE TABLE archives_loan_lines (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    loan_id INTEGER NOT NULL REFERENCES archives_loans(id),
    item_id INTEGER NOT NULL REFERENCES archives_items(id),
    status TEXT NOT NULL CHECK (status IN
        ('reserved', 'dispatched', 'returned')),
    condition_out TEXT CHECK (condition_out IN
        ('excellent', 'good', 'fair', 'poor', 'fragile')),
    condition_in TEXT CHECK (condition_in IN
        ('excellent', 'good', 'fair', 'poor', 'fragile')),
    checked_out_on TEXT,
    returned_on TEXT,
    damaged INTEGER NOT NULL DEFAULT 0 CHECK (damaged IN (0, 1)),
    damage_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (loan_id, item_id),
    CHECK ((condition_out IS NOT NULL) = (checked_out_on IS NOT NULL)),
    CHECK ((status = 'returned') = (returned_on IS NOT NULL)),
    CHECK ((status = 'returned') = (condition_in IS NOT NULL)),
    CHECK (status = 'reserved' OR condition_out IS NOT NULL),
    CHECK (damaged = 0 OR damage_notes <> ''),
    CHECK (damaged = 0 OR status = 'returned')
);
CREATE TABLE archives_digitisation_jobs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    item_id INTEGER NOT NULL REFERENCES archives_items(id),
    file_format TEXT NOT NULL CHECK (file_format IN
        ('tiff', 'jpeg', 'pdf', 'wav', 'mp4')),
    resolution_dpi INTEGER
        CHECK (resolution_dpi BETWEEN 72 AND 2400),
    checksum TEXT NOT NULL DEFAULT '',
    rights_status TEXT NOT NULL CHECK (rights_status IN
        ('cleared', 'restricted', 'unknown', 'orphan')),
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'in_progress', 'completed', 'cancelled')),
    planned_on TEXT NOT NULL,
    started_on TEXT,
    completed_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (file_format NOT IN ('tiff', 'jpeg')
        OR resolution_dpi IS NOT NULL),
    CHECK (file_format NOT IN ('wav', 'mp4')
        OR resolution_dpi IS NULL),
    CHECK (status NOT IN ('in_progress', 'completed')
        OR started_on IS NOT NULL),
    CHECK (started_on IS NULL
        OR status IN ('in_progress', 'completed', 'cancelled')),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (status <> 'completed' OR checksum <> ''),
    CHECK (completed_on IS NULL OR completed_on >= started_on),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE TABLE archives_readings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    location_id INTEGER NOT NULL REFERENCES archives_locations(id),
    taken_on TEXT NOT NULL,
    temp_tenths_c INTEGER NOT NULL
        CHECK (temp_tenths_c BETWEEN -200 AND 600),
    humidity_pct INTEGER NOT NULL
        CHECK (humidity_pct BETWEEN 0 AND 100),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE archives_deaccessions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    item_id INTEGER NOT NULL REFERENCES archives_items(id),
    proposer TEXT NOT NULL,
    reason TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN
        ('transfer', 'sale', 'destruction', 'return_to_donor')),
    status TEXT NOT NULL CHECK (status IN
        ('proposed', 'approved', 'rejected')),
    proposed_on TEXT NOT NULL,
    approver TEXT NOT NULL DEFAULT '',
    decision_reason TEXT NOT NULL DEFAULT '',
    decided_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status IN ('approved', 'rejected'))
        = (decided_on IS NOT NULL)),
    CHECK (status = 'proposed' OR approver <> ''),
    CHECK (status <> 'rejected' OR decision_reason <> ''),
    CHECK (decided_on IS NULL OR decided_on >= proposed_on)
);
CREATE INDEX idx_archives_items_location
    ON archives_items(location_id, status);
CREATE INDEX idx_archives_items_status
    ON archives_items(status, category);
CREATE INDEX idx_archives_treatments_item
    ON archives_treatments(item_id, status);
CREATE INDEX idx_archives_treatment_costs_treatment
    ON archives_treatment_costs(treatment_id, on_date);
CREATE INDEX idx_archives_loans_status
    ON archives_loans(status, ends_on);
CREATE INDEX idx_archives_loan_lines_loan
    ON archives_loan_lines(loan_id, status);
CREATE INDEX idx_archives_loan_lines_item
    ON archives_loan_lines(item_id, status);
CREATE INDEX idx_archives_digitisation_item
    ON archives_digitisation_jobs(item_id, status);
CREATE INDEX idx_archives_readings_location
    ON archives_readings(location_id, taken_on);
CREATE INDEX idx_archives_deaccessions_item
    ON archives_deaccessions(item_id, status);
"""

_MIGRATION_77 = """
CREATE TABLE feeders_routes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    terminus_town TEXT NOT NULL,
    distance_m INTEGER NOT NULL
        CHECK (distance_m BETWEEN 100 AND 200000),
    scheduled_minutes INTEGER NOT NULL
        CHECK (scheduled_minutes BETWEEN 5 AND 240),
    kind TEXT NOT NULL CHECK (kind IN
        ('town_link', 'mainline_link', 'park_and_ride',
         'event_shuttle')),
    status TEXT NOT NULL CHECK (status IN
        ('active', 'suspended', 'retired')),
    created_at TEXT NOT NULL
);
CREATE TABLE feeders_stops (
    id INTEGER PRIMARY KEY,
    route_id INTEGER NOT NULL REFERENCES feeders_routes(id),
    sequence INTEGER NOT NULL CHECK (sequence BETWEEN 1 AND 100),
    name TEXT NOT NULL,
    offset_minutes INTEGER NOT NULL
        CHECK (offset_minutes BETWEEN 0 AND 240),
    interchange INTEGER NOT NULL DEFAULT 0 CHECK (interchange IN (0, 1)),
    at_station INTEGER NOT NULL DEFAULT 0 CHECK (at_station IN (0, 1)),
    created_at TEXT NOT NULL,
    UNIQUE (route_id, sequence),
    UNIQUE (route_id, offset_minutes),
    CHECK (sequence > 1 OR offset_minutes = 0)
);
CREATE TABLE feeders_buses (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    registration TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    seats INTEGER NOT NULL CHECK (seats BETWEEN 4 AND 80),
    wheelchair_spaces INTEGER NOT NULL DEFAULT 0
        CHECK (wheelchair_spaces BETWEEN 0 AND 6),
    step_free INTEGER NOT NULL DEFAULT 0 CHECK (step_free IN (0, 1)),
    has_lift INTEGER NOT NULL DEFAULT 0 CHECK (has_lift IN (0, 1)),
    test_expires_on TEXT NOT NULL,
    insurance_expires_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('active', 'off_road', 'retired')),
    created_at TEXT NOT NULL,
    CHECK (wheelchair_spaces < seats),
    CHECK (wheelchair_spaces = 0 OR step_free = 1 OR has_lift = 1)
);
CREATE TABLE feeders_drivers (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL UNIQUE REFERENCES people(id),
    licence_category TEXT NOT NULL
        CHECK (licence_category IN ('D', 'D1')),
    licence_expires_on TEXT NOT NULL,
    medical_expires_on TEXT NOT NULL,
    max_driving_minutes INTEGER NOT NULL
        CHECK (max_driving_minutes BETWEEN 60 AND 600),
    min_rest_minutes INTEGER NOT NULL
        CHECK (min_rest_minutes BETWEEN 15 AND 240),
    status TEXT NOT NULL CHECK (status IN ('active', 'suspended')),
    created_at TEXT NOT NULL
);
CREATE TABLE feeders_trips (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    route_id INTEGER NOT NULL REFERENCES feeders_routes(id),
    trip_date TEXT NOT NULL,
    direction TEXT NOT NULL CHECK (direction IN
        ('to_station', 'from_station')),
    depart_min INTEGER NOT NULL CHECK (depart_min BETWEEN 0 AND 1439),
    arrive_min INTEGER NOT NULL CHECK (arrive_min BETWEEN 0 AND 1439),
    bus_id INTEGER REFERENCES feeders_buses(id),
    driver_id INTEGER REFERENCES feeders_drivers(id),
    service_id INTEGER REFERENCES services(id),
    status TEXT NOT NULL CHECK (status IN
        ('scheduled', 'boarding', 'departed', 'arrived', 'cancelled')),
    disrupted INTEGER NOT NULL DEFAULT 0 CHECK (disrupted IN (0, 1)),
    disruption_reason TEXT NOT NULL DEFAULT '',
    replacement_count INTEGER NOT NULL DEFAULT 0
        CHECK (replacement_count >= 0),
    boarding_min INTEGER CHECK (boarding_min BETWEEN 0 AND 1439),
    actual_depart_min INTEGER
        CHECK (actual_depart_min BETWEEN 0 AND 1439),
    actual_arrive_min INTEGER
        CHECK (actual_arrive_min BETWEEN 0 AND 1439),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (arrive_min > depart_min),
    CHECK ((status IN ('boarding', 'departed', 'arrived'))
        = (boarding_min IS NOT NULL)),
    CHECK ((status IN ('departed', 'arrived'))
        = (actual_depart_min IS NOT NULL)),
    CHECK ((status = 'arrived') = (actual_arrive_min IS NOT NULL)),
    CHECK (actual_arrive_min IS NULL
        OR actual_arrive_min >= actual_depart_min),
    CHECK (boarding_min IS NULL OR boarding_min <= depart_min),
    CHECK (disrupted = 0 OR disruption_reason <> ''),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (status NOT IN ('boarding', 'departed', 'arrived')
        OR (bus_id IS NOT NULL AND driver_id IS NOT NULL))
);
CREATE TABLE feeders_bookings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    trip_id INTEGER NOT NULL REFERENCES feeders_trips(id),
    passenger_name TEXT NOT NULL,
    party_size INTEGER NOT NULL CHECK (party_size BETWEEN 1 AND 80),
    wheelchair_spaces INTEGER NOT NULL DEFAULT 0
        CHECK (wheelchair_spaces BETWEEN 0 AND 6),
    fare_class TEXT NOT NULL CHECK (fare_class IN
        ('adult', 'concession', 'child')),
    fare_per_passenger_cents INTEGER NOT NULL
        CHECK (fare_per_passenger_cents >= 0),
    fare_cents INTEGER NOT NULL CHECK (fare_cents >= 0),
    paid INTEGER NOT NULL DEFAULT 0 CHECK (paid IN (0, 1)),
    payment_method TEXT NOT NULL DEFAULT '' CHECK (payment_method IN
        ('', 'card', 'cash', 'voucher', 'pass')),
    status TEXT NOT NULL CHECK (status IN
        ('booked', 'checked_in', 'no_show', 'cancelled')),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (wheelchair_spaces <= party_size),
    CHECK (fare_cents = fare_per_passenger_cents * party_size),
    CHECK ((paid = 1) = (payment_method <> ''))
);
CREATE INDEX idx_feeders_routes_station
    ON feeders_routes(station_id, status);
CREATE INDEX idx_feeders_stops_route
    ON feeders_stops(route_id, sequence);
CREATE INDEX idx_feeders_buses_status
    ON feeders_buses(status, test_expires_on);
CREATE INDEX idx_feeders_drivers_status
    ON feeders_drivers(status, licence_expires_on);
CREATE INDEX idx_feeders_trips_route_date
    ON feeders_trips(route_id, trip_date, status);
CREATE INDEX idx_feeders_trips_date
    ON feeders_trips(trip_date, status);
CREATE INDEX idx_feeders_trips_bus_date
    ON feeders_trips(bus_id, trip_date);
CREATE INDEX idx_feeders_trips_driver_date
    ON feeders_trips(driver_id, trip_date);
CREATE INDEX idx_feeders_trips_service
    ON feeders_trips(service_id);
CREATE INDEX idx_feeders_bookings_trip
    ON feeders_bookings(trip_id, status);
"""

_MIGRATION_78 = """
-- Legacies: pledged bequests from living supporters, estates in
-- probate, receipts and costs as ledgers, restricted-fund
-- allocations with spends, memorial recognition and second-person
-- write-offs of shortfalls.  Received/allocated/spent balances are
-- derived from the ledgers, never stored.
CREATE TABLE legacies_pledges (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    supporter_name TEXT NOT NULL,
    member_id INTEGER REFERENCES members(id),
    contact_email TEXT NOT NULL DEFAULT '',
    contact_phone TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN
        ('pecuniary', 'residuary_share', 'specific_asset')),
    estimated_cents INTEGER NOT NULL DEFAULT 0
        CHECK (estimated_cents BETWEEN 0 AND 10000000000),
    share_percent INTEGER CHECK (share_percent BETWEEN 1 AND 100),
    asset_description TEXT NOT NULL DEFAULT '',
    restriction_category TEXT NOT NULL DEFAULT 'unrestricted'
        CHECK (restriction_category IN
        ('unrestricted', 'locomotive', 'rolling_stock', 'track',
         'stations', 'education', 'general')),
    restriction_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('pledged', 'confirmed', 'withdrawn', 'matured')),
    pledged_on TEXT NOT NULL,
    confirmed_on TEXT,
    withdrawn_on TEXT,
    withdrawn_reason TEXT NOT NULL DEFAULT '',
    matured_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (kind <> 'pecuniary'
        OR (estimated_cents > 0 AND share_percent IS NULL
            AND asset_description = '')),
    CHECK (kind <> 'residuary_share'
        OR (share_percent IS NOT NULL AND asset_description = '')),
    CHECK (kind <> 'specific_asset'
        OR (asset_description <> '' AND share_percent IS NULL)),
    CHECK ((restriction_category = 'unrestricted')
        = (restriction_text = '')),
    CHECK (status <> 'confirmed' OR confirmed_on IS NOT NULL),
    CHECK (status <> 'pledged' OR confirmed_on IS NULL),
    CHECK (confirmed_on IS NULL OR confirmed_on >= pledged_on),
    CHECK ((status = 'withdrawn') = (withdrawn_on IS NOT NULL)),
    CHECK (status <> 'withdrawn' OR withdrawn_reason <> ''),
    CHECK (withdrawn_on IS NULL OR withdrawn_on >= pledged_on),
    CHECK ((status = 'matured') = (matured_on IS NOT NULL))
);
CREATE TABLE legacies_estates (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    deceased_name TEXT NOT NULL,
    pledge_id INTEGER UNIQUE REFERENCES legacies_pledges(id),
    date_of_death TEXT NOT NULL,
    notified_on TEXT NOT NULL,
    executor_name TEXT NOT NULL,
    executor_firm TEXT NOT NULL DEFAULT '',
    solicitor_name TEXT NOT NULL DEFAULT '',
    solicitor_firm TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN
        ('pecuniary', 'residuary_share', 'specific_asset')),
    share_percent INTEGER CHECK (share_percent BETWEEN 1 AND 100),
    asset_description TEXT NOT NULL DEFAULT '',
    restriction_category TEXT NOT NULL DEFAULT 'unrestricted'
        CHECK (restriction_category IN
        ('unrestricted', 'locomotive', 'rolling_stock', 'track',
         'stations', 'education', 'general')),
    restriction_text TEXT NOT NULL DEFAULT '',
    expected_cents INTEGER NOT NULL DEFAULT 0
        CHECK (expected_cents BETWEEN 0 AND 10000000000),
    final_entitlement_cents INTEGER
        CHECK (final_entitlement_cents BETWEEN 0 AND 10000000000),
    status TEXT NOT NULL CHECK (status IN
        ('notified', 'probate', 'administering', 'distributing',
         'contested', 'closed')),
    status_since TEXT NOT NULL,
    probate_applied_on TEXT,
    probate_granted_on TEXT,
    contested_from TEXT CHECK (contested_from IN
        ('notified', 'probate', 'administering', 'distributing')),
    contested_on TEXT,
    contest_reason TEXT NOT NULL DEFAULT '',
    acknowledged_on TEXT,
    acknowledgement_method TEXT CHECK (acknowledgement_method IN
        ('letter', 'email', 'phone', 'visit')),
    closed_on TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    written_off_cents INTEGER NOT NULL DEFAULT 0
        CHECK (written_off_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (notified_on >= date_of_death),
    CHECK (kind <> 'pecuniary'
        OR (expected_cents > 0 AND share_percent IS NULL
            AND asset_description = '')),
    CHECK (kind <> 'residuary_share'
        OR (share_percent IS NOT NULL AND asset_description = '')),
    CHECK (kind <> 'specific_asset'
        OR (asset_description <> '' AND share_percent IS NULL)),
    CHECK ((restriction_category = 'unrestricted')
        = (restriction_text = '')),
    CHECK (probate_applied_on IS NULL
        OR probate_applied_on >= notified_on),
    CHECK (probate_granted_on IS NULL
        OR probate_granted_on >= date_of_death),
    CHECK (probate_granted_on IS NULL OR probate_applied_on IS NULL
        OR probate_granted_on >= probate_applied_on),
    CHECK (status <> 'probate'
        OR (probate_applied_on IS NOT NULL
            AND probate_granted_on IS NULL)),
    CHECK (status NOT IN ('administering', 'distributing', 'closed')
        OR probate_granted_on IS NOT NULL),
    CHECK ((status = 'contested') = (contested_from IS NOT NULL)),
    CHECK ((status = 'contested') = (contested_on IS NOT NULL)),
    CHECK (status <> 'contested' OR contest_reason <> ''),
    CHECK ((acknowledged_on IS NOT NULL)
        = (acknowledgement_method IS NOT NULL)),
    CHECK (acknowledged_on IS NULL OR acknowledged_on >= notified_on),
    CHECK ((status = 'closed') = (closed_on IS NOT NULL))
);
CREATE TABLE legacies_receipts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    estate_id INTEGER NOT NULL REFERENCES legacies_estates(id),
    received_on TEXT NOT NULL,
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 10000000000),
    method TEXT NOT NULL CHECK (method IN
        ('transfer', 'cheque', 'cash', 'asset_sale')),
    interim INTEGER NOT NULL DEFAULT 0 CHECK (interim IN (0, 1)),
    reference TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE legacies_costs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    estate_id INTEGER NOT NULL REFERENCES legacies_estates(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('legal', 'administration', 'valuation', 'tax', 'other')),
    incurred_on TEXT NOT NULL,
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 10000000000),
    payee TEXT NOT NULL DEFAULT '',
    reference TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE legacies_allocations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    estate_id INTEGER NOT NULL REFERENCES legacies_estates(id),
    purpose_name TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('locomotive', 'rolling_stock', 'track', 'stations',
         'education', 'general')),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 10000000000),
    appeal_id INTEGER REFERENCES appeals(id),
    budget_id INTEGER REFERENCES budgets(id),
    cost_centre TEXT CHECK (cost_centre IN
        ('operations', 'rolling_stock', 'infrastructure',
         'commercial', 'museum', 'administration')),
    status TEXT NOT NULL CHECK (status IN ('allocated', 'released')),
    allocated_on TEXT NOT NULL,
    released_on TEXT,
    release_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (cost_centre IS NULL OR budget_id IS NOT NULL),
    CHECK ((status = 'released') = (released_on IS NOT NULL)),
    CHECK (status <> 'released' OR release_reason <> ''),
    CHECK (released_on IS NULL OR released_on >= allocated_on)
);
CREATE TABLE legacies_spends (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    allocation_id INTEGER NOT NULL
        REFERENCES legacies_allocations(id),
    spent_on TEXT NOT NULL,
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 10000000000),
    payee TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE legacies_recognitions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    estate_id INTEGER NOT NULL REFERENCES legacies_estates(id),
    kind TEXT NOT NULL CHECK (kind IN ('plaque', 'naming')),
    inscription TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'installed', 'cancelled')),
    recorded_on TEXT NOT NULL,
    installed_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'installed') = (installed_on IS NOT NULL)),
    CHECK (installed_on IS NULL OR installed_on >= recorded_on),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE UNIQUE INDEX idx_legacies_recognitions_live
    ON legacies_recognitions(estate_id, kind)
    WHERE status IN ('planned', 'installed');
CREATE TABLE legacies_writeoffs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    estate_id INTEGER NOT NULL REFERENCES legacies_estates(id),
    proposer TEXT NOT NULL,
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 10000000000),
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('proposed', 'approved', 'rejected')),
    proposed_on TEXT NOT NULL,
    approver TEXT NOT NULL DEFAULT '',
    decision_reason TEXT NOT NULL DEFAULT '',
    decided_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status IN ('approved', 'rejected'))
        = (decided_on IS NOT NULL)),
    CHECK (status = 'proposed' OR approver <> ''),
    CHECK (status <> 'rejected' OR decision_reason <> ''),
    CHECK (decided_on IS NULL OR decided_on >= proposed_on)
);
CREATE INDEX idx_legacies_pledges_status
    ON legacies_pledges(status, kind);
CREATE INDEX idx_legacies_estates_status
    ON legacies_estates(status, notified_on);
CREATE INDEX idx_legacies_receipts_estate
    ON legacies_receipts(estate_id, received_on);
CREATE INDEX idx_legacies_costs_estate
    ON legacies_costs(estate_id, incurred_on);
CREATE INDEX idx_legacies_allocations_estate
    ON legacies_allocations(estate_id, status);
CREATE INDEX idx_legacies_allocations_category
    ON legacies_allocations(category, status);
CREATE INDEX idx_legacies_spends_allocation
    ON legacies_spends(allocation_id, spent_on);
CREATE INDEX idx_legacies_recognitions_estate
    ON legacies_recognitions(estate_id, status);
CREATE INDEX idx_legacies_writeoffs_estate
    ON legacies_writeoffs(estate_id, status);
"""

_MIGRATION_79 = """
CREATE TABLE sponsorships_assets (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('locomotive', 'vehicle', 'station', 'structure',
         'signal_box', 'other')),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    station_id INTEGER REFERENCES stations(id),
    structure_id INTEGER REFERENCES structures(id),
    signal_asset_id INTEGER REFERENCES signal_assets(id),
    name TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('exclusive', 'shared')),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (locomotive_id IS NULL OR kind = 'locomotive'),
    CHECK (vehicle_id IS NULL OR kind = 'vehicle'),
    CHECK (station_id IS NULL OR kind = 'station'),
    CHECK (structure_id IS NULL OR kind = 'structure'),
    CHECK (signal_asset_id IS NULL OR kind = 'signal_box')
);
CREATE UNIQUE INDEX idx_sponsorships_assets_locomotive
    ON sponsorships_assets(locomotive_id)
    WHERE locomotive_id IS NOT NULL;
CREATE UNIQUE INDEX idx_sponsorships_assets_vehicle
    ON sponsorships_assets(vehicle_id) WHERE vehicle_id IS NOT NULL;
CREATE UNIQUE INDEX idx_sponsorships_assets_station
    ON sponsorships_assets(station_id) WHERE station_id IS NOT NULL;
CREATE UNIQUE INDEX idx_sponsorships_assets_structure
    ON sponsorships_assets(structure_id) WHERE structure_id IS NOT NULL;
CREATE UNIQUE INDEX idx_sponsorships_assets_signal
    ON sponsorships_assets(signal_asset_id)
    WHERE signal_asset_id IS NOT NULL;
CREATE TABLE sponsorships_sponsors (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('company', 'individual', 'trust')),
    contact_name TEXT NOT NULL DEFAULT '',
    contact_email TEXT NOT NULL DEFAULT '',
    contact_phone TEXT NOT NULL DEFAULT '',
    customer_id INTEGER REFERENCES customers(id),
    status TEXT NOT NULL CHECK (status IN ('active', 'inactive')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE sponsorships_agreements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    sponsor_id INTEGER NOT NULL REFERENCES sponsorships_sponsors(id),
    asset_id INTEGER NOT NULL REFERENCES sponsorships_assets(id),
    predecessor_id INTEGER REFERENCES sponsorships_agreements(id),
    tier TEXT NOT NULL CHECK (tier IN ('exclusive', 'shared')),
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    years INTEGER NOT NULL CHECK (years BETWEEN 1 AND 10),
    annual_fee_cents INTEGER NOT NULL
        CHECK (annual_fee_cents BETWEEN 1 AND 100000000),
    billing_cycle TEXT NOT NULL
        CHECK (billing_cycle IN ('annual', 'quarterly')),
    naming_rights INTEGER NOT NULL DEFAULT 0
        CHECK (naming_rights IN (0, 1)),
    display_name TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'active', 'expired', 'terminated', 'renewed',
         'cancelled')),
    signed_on TEXT NOT NULL,
    activated_on TEXT,
    terminated_on TEXT,
    termination_kind TEXT CHECK (termination_kind IN
        ('non_payment', 'sponsor_request', 'mutual', 'breach')),
    termination_reason TEXT NOT NULL DEFAULT '',
    termination_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (termination_fee_cents BETWEEN 0 AND 1000000000),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on > starts_on),
    CHECK (tier <> 'exclusive' OR years BETWEEN 3 AND 10),
    CHECK (tier <> 'shared' OR years BETWEEN 1 AND 5),
    CHECK (naming_rights = 0 OR tier = 'exclusive'),
    CHECK ((naming_rights = 1) = (display_name <> '')),
    CHECK (status NOT IN ('active', 'expired', 'terminated', 'renewed')
        OR activated_on IS NOT NULL),
    CHECK ((status = 'terminated') = (terminated_on IS NOT NULL)),
    CHECK ((status = 'terminated') = (termination_kind IS NOT NULL)),
    CHECK (status <> 'terminated' OR termination_reason <> ''),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (terminated_on IS NULL OR terminated_on <= ends_on),
    CHECK (predecessor_id IS NULL OR predecessor_id <> id)
);
CREATE TABLE sponsorships_instalments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    agreement_id INTEGER NOT NULL
        REFERENCES sponsorships_agreements(id),
    seq INTEGER NOT NULL CHECK (seq BETWEEN 1 AND 40),
    due_on TEXT NOT NULL,
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 1000000000),
    created_at TEXT NOT NULL,
    UNIQUE (agreement_id, seq)
);
CREATE TABLE sponsorships_payments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    instalment_id INTEGER NOT NULL
        REFERENCES sponsorships_instalments(id),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 1000000000),
    paid_on TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN
        ('bank_transfer', 'card', 'cash', 'cheque', 'other')),
    reference TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE sponsorships_plaques (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    agreement_id INTEGER NOT NULL
        REFERENCES sponsorships_agreements(id),
    text TEXT NOT NULL CHECK (length(text) BETWEEN 3 AND 120),
    status TEXT NOT NULL CHECK (status IN
        ('proposed', 'approved', 'rejected', 'installed',
         'superseded')),
    proposer TEXT NOT NULL,
    proposed_on TEXT NOT NULL,
    approver TEXT NOT NULL DEFAULT '',
    decided_on TEXT,
    decision_reason TEXT NOT NULL DEFAULT '',
    installed_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status IN ('approved', 'rejected', 'installed',
                        'superseded'))
        = (decided_on IS NOT NULL)),
    CHECK (status = 'proposed' OR approver <> ''),
    CHECK (status <> 'rejected' OR decision_reason <> ''),
    CHECK ((status IN ('installed', 'superseded'))
        = (installed_on IS NOT NULL)),
    CHECK (decided_on IS NULL OR decided_on >= proposed_on),
    CHECK (installed_on IS NULL OR installed_on >= decided_on)
);
CREATE TABLE sponsorships_benefit_uses (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    agreement_id INTEGER NOT NULL
        REFERENCES sponsorships_agreements(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('footplate_ride', 'gala_ticket', 'cab_visit',
         'workshop_tour')),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    used_on TEXT NOT NULL,
    agreement_year INTEGER NOT NULL
        CHECK (agreement_year BETWEEN 1 AND 10),
    guest_name TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_sponsorships_assets_status
    ON sponsorships_assets(status, kind, tier);
CREATE INDEX idx_sponsorships_sponsors_status
    ON sponsorships_sponsors(status, kind);
CREATE INDEX idx_sponsorships_agreements_asset
    ON sponsorships_agreements(asset_id, status, starts_on, ends_on);
CREATE INDEX idx_sponsorships_agreements_sponsor
    ON sponsorships_agreements(sponsor_id, status);
CREATE INDEX idx_sponsorships_agreements_status
    ON sponsorships_agreements(status, ends_on);
CREATE INDEX idx_sponsorships_instalments_agreement
    ON sponsorships_instalments(agreement_id, due_on);
CREATE INDEX idx_sponsorships_payments_instalment
    ON sponsorships_payments(instalment_id, paid_on);
CREATE INDEX idx_sponsorships_plaques_agreement
    ON sponsorships_plaques(agreement_id, status);
CREATE INDEX idx_sponsorships_benefit_uses_agreement
    ON sponsorships_benefit_uses(agreement_id, agreement_year, kind);
"""

_MIGRATION_80 = """
CREATE TABLE auctions_sales (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    venue TEXT NOT NULL,
    sale_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('draft', 'catalogued', 'open', 'closed', 'settled',
         'cancelled')),
    buyer_premium_percent INTEGER NOT NULL
        CHECK (buyer_premium_percent BETWEEN 0 AND 50),
    seller_commission_percent INTEGER NOT NULL
        CHECK (seller_commission_percent BETWEEN 0 AND 50),
    lot_fee_cents INTEGER NOT NULL DEFAULT 0
        CHECK (lot_fee_cents BETWEEN 0 AND 100000),
    payment_due_days INTEGER NOT NULL DEFAULT 7
        CHECK (payment_due_days BETWEEN 1 AND 90),
    collection_due_days INTEGER NOT NULL DEFAULT 14
        CHECK (collection_due_days BETWEEN 1 AND 180),
    return_due_days INTEGER NOT NULL DEFAULT 21
        CHECK (return_due_days BETWEEN 1 AND 180),
    catalogued_on TEXT,
    catalogued_by TEXT NOT NULL DEFAULT '',
    opened_on TEXT,
    closed_on TEXT,
    closed_by TEXT NOT NULL DEFAULT '',
    settled_on TEXT,
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status NOT IN ('catalogued', 'open', 'closed', 'settled')
        OR catalogued_on IS NOT NULL),
    CHECK (status <> 'draft' OR catalogued_on IS NULL),
    CHECK (catalogued_on IS NULL OR catalogued_by <> ''),
    CHECK ((status IN ('open', 'closed', 'settled'))
        = (opened_on IS NOT NULL)),
    CHECK ((status IN ('closed', 'settled'))
        = (closed_on IS NOT NULL)),
    CHECK (closed_on IS NULL OR closed_by <> ''),
    CHECK ((status = 'settled') = (settled_on IS NOT NULL)),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL)),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (opened_on IS NULL OR opened_on >= catalogued_on),
    CHECK (closed_on IS NULL OR closed_on >= opened_on),
    CHECK (settled_on IS NULL OR settled_on >= closed_on)
);
CREATE TABLE auctions_bidders (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    sale_id INTEGER NOT NULL REFERENCES auctions_sales(id),
    paddle_number INTEGER NOT NULL
        CHECK (paddle_number BETWEEN 1 AND 9999),
    name TEXT NOT NULL,
    customer_id INTEGER REFERENCES customers(id),
    email TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('registered', 'suspended')),
    registered_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (sale_id, paddle_number)
);
CREATE UNIQUE INDEX idx_auctions_bidders_customer
    ON auctions_bidders(sale_id, customer_id)
    WHERE customer_id IS NOT NULL;
CREATE TABLE auctions_lots (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    sale_id INTEGER NOT NULL REFERENCES auctions_sales(id),
    lot_number INTEGER NOT NULL CHECK (lot_number BETWEEN 1 AND 9999),
    title TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('nameplate', 'shedplate', 'sign', 'poster', 'timetable',
         'model', 'book', 'photograph', 'ephemera', 'other')),
    description TEXT NOT NULL DEFAULT '',
    condition TEXT NOT NULL CHECK (condition IN
        ('mint', 'excellent', 'good', 'fair', 'poor')),
    provenance TEXT NOT NULL DEFAULT '',
    seller_name TEXT NOT NULL,
    seller_customer_id INTEGER REFERENCES customers(id),
    estimate_low_cents INTEGER NOT NULL
        CHECK (estimate_low_cents BETWEEN 100 AND 1000000000),
    estimate_high_cents INTEGER NOT NULL
        CHECK (estimate_high_cents BETWEEN 100 AND 1000000000),
    reserve_cents INTEGER NOT NULL DEFAULT 0
        CHECK (reserve_cents BETWEEN 0 AND 1000000000),
    status TEXT NOT NULL CHECK (status IN
        ('consigned', 'catalogued', 'sold', 'unsold', 'withdrawn')),
    hammer_cents INTEGER
        CHECK (hammer_cents BETWEEN 1 AND 1000000000),
    buyer_bidder_id INTEGER REFERENCES auctions_bidders(id),
    premium_cents INTEGER
        CHECK (premium_cents BETWEEN 0 AND 1000000000),
    commission_cents INTEGER
        CHECK (commission_cents BETWEEN 0 AND 1000000000),
    fee_cents INTEGER CHECK (fee_cents BETWEEN 0 AND 100000),
    buyer_total_cents INTEGER
        CHECK (buyer_total_cents BETWEEN 1 AND 2000000000),
    seller_proceeds_cents INTEGER
        CHECK (seller_proceeds_cents BETWEEN 0 AND 1000000000),
    hammered_on TEXT,
    collected_on TEXT,
    collected_by TEXT NOT NULL DEFAULT '',
    returned_on TEXT,
    returned_to TEXT NOT NULL DEFAULT '',
    withdrawn_on TEXT,
    withdrawn_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (sale_id, lot_number),
    CHECK (estimate_high_cents >= estimate_low_cents),
    CHECK (reserve_cents <= estimate_high_cents),
    CHECK ((status = 'sold') = (hammer_cents IS NOT NULL)),
    CHECK ((status = 'sold') = (buyer_bidder_id IS NOT NULL)),
    CHECK ((status = 'sold') = (premium_cents IS NOT NULL)),
    CHECK ((status = 'sold') = (commission_cents IS NOT NULL)),
    CHECK ((status = 'sold') = (fee_cents IS NOT NULL)),
    CHECK ((status = 'sold') = (buyer_total_cents IS NOT NULL)),
    CHECK ((status = 'sold') = (seller_proceeds_cents IS NOT NULL)),
    CHECK ((status IN ('sold', 'unsold'))
        = (hammered_on IS NOT NULL)),
    CHECK (status <> 'sold' OR hammer_cents >= reserve_cents),
    CHECK (status <> 'sold'
        OR buyer_total_cents = hammer_cents + premium_cents),
    CHECK (status <> 'sold' OR seller_proceeds_cents
        = hammer_cents - commission_cents - fee_cents),
    CHECK (collected_on IS NULL OR status = 'sold'),
    CHECK (collected_on IS NULL OR collected_by <> ''),
    CHECK (collected_on IS NULL OR collected_on >= hammered_on),
    CHECK (returned_on IS NULL
        OR status IN ('unsold', 'withdrawn')),
    CHECK (returned_on IS NULL OR returned_to <> ''),
    CHECK (collected_on IS NULL OR returned_on IS NULL),
    CHECK ((status = 'withdrawn') = (withdrawn_on IS NOT NULL)),
    CHECK (status <> 'withdrawn' OR withdrawn_reason <> '')
);
CREATE TABLE auctions_bids (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    lot_id INTEGER NOT NULL REFERENCES auctions_lots(id),
    bidder_id INTEGER NOT NULL REFERENCES auctions_bidders(id),
    kind TEXT NOT NULL CHECK (kind IN ('floor', 'absentee', 'proxy')),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 1000000000),
    max_cents INTEGER NOT NULL
        CHECK (max_cents BETWEEN 1 AND 1000000000),
    placed_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (max_cents >= amount_cents)
);
CREATE TABLE auctions_payments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    lot_id INTEGER NOT NULL REFERENCES auctions_lots(id),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 1000000000),
    paid_on TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN
        ('bank_transfer', 'card', 'cash', 'cheque', 'other')),
    reference TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE auctions_payouts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    lot_id INTEGER NOT NULL UNIQUE REFERENCES auctions_lots(id),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 0 AND 1000000000),
    paid_on TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN
        ('bank_transfer', 'card', 'cash', 'cheque', 'other')),
    reference TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_auctions_sales_status
    ON auctions_sales(status, sale_on);
CREATE INDEX idx_auctions_lots_sale
    ON auctions_lots(sale_id, status, lot_number);
CREATE INDEX idx_auctions_lots_seller
    ON auctions_lots(seller_customer_id, status);
CREATE INDEX idx_auctions_bidders_sale
    ON auctions_bidders(sale_id, status, paddle_number);
CREATE INDEX idx_auctions_bids_lot
    ON auctions_bids(lot_id, bidder_id, id);
CREATE INDEX idx_auctions_payments_lot
    ON auctions_payments(lot_id, paid_on);
CREATE INDEX idx_auctions_payouts_lot
    ON auctions_payouts(lot_id, paid_on);
"""

_MIGRATION_81 = """
CREATE TABLE camping_coaches (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    berths INTEGER NOT NULL CHECK (berths BETWEEN 1 AND 12),
    bedrooms INTEGER NOT NULL CHECK (bedrooms BETWEEN 1 AND 6),
    has_shower INTEGER NOT NULL DEFAULT 0 CHECK (has_shower IN (0, 1)),
    has_kitchen INTEGER NOT NULL DEFAULT 0 CHECK (has_kitchen IN (0, 1)),
    heating TEXT NOT NULL
        CHECK (heating IN ('none', 'electric', 'gas', 'stove')),
    dogs_allowed INTEGER NOT NULL DEFAULT 0
        CHECK (dogs_allowed IN (0, 1)),
    peak_rate_cents INTEGER NOT NULL
        CHECK (peak_rate_cents BETWEEN 1 AND 1000000),
    offpeak_rate_cents INTEGER NOT NULL
        CHECK (offpeak_rate_cents BETWEEN 1 AND 1000000),
    status TEXT NOT NULL CHECK (status IN ('active', 'retired')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (bedrooms <= berths),
    CHECK (peak_rate_cents >= offpeak_rate_cents)
);
CREATE UNIQUE INDEX idx_camping_coaches_vehicle
    ON camping_coaches(vehicle_id) WHERE vehicle_id IS NOT NULL;
CREATE TABLE camping_bookings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    coach_id INTEGER NOT NULL REFERENCES camping_coaches(id),
    customer_id INTEGER REFERENCES customers(id),
    guest_name TEXT NOT NULL,
    guest_email TEXT NOT NULL DEFAULT '',
    adults INTEGER NOT NULL CHECK (adults BETWEEN 1 AND 12),
    children INTEGER NOT NULL DEFAULT 0
        CHECK (children BETWEEN 0 AND 10),
    dogs INTEGER NOT NULL DEFAULT 0 CHECK (dogs BETWEEN 0 AND 2),
    checkin_on TEXT NOT NULL,
    checkout_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('enquiry', 'reserved', 'confirmed', 'checked_in',
         'checked_out', 'cancelled', 'no_show')),
    reserved_until TEXT,
    confirmed_on TEXT,
    peak_rate_cents INTEGER
        CHECK (peak_rate_cents BETWEEN 1 AND 1000000),
    offpeak_rate_cents INTEGER
        CHECK (offpeak_rate_cents BETWEEN 1 AND 1000000),
    child_rate_cents INTEGER
        CHECK (child_rate_cents BETWEEN 0 AND 100000),
    dog_rate_cents INTEGER CHECK (dog_rate_cents BETWEEN 0 AND 100000),
    price_cents INTEGER CHECK (price_cents BETWEEN 1 AND 100000000),
    deposit_cents INTEGER CHECK (deposit_cents BETWEEN 1 AND 100000000),
    damage_hold_cents INTEGER
        CHECK (damage_hold_cents BETWEEN 0 AND 100000000),
    deposit_due_on TEXT,
    balance_due_on TEXT,
    checked_in_on TEXT,
    checked_out_on TEXT,
    cancelled_on TEXT,
    no_show_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    refund_percent INTEGER NOT NULL DEFAULT 0
        CHECK (refund_percent BETWEEN 0 AND 100),
    refund_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refund_cents BETWEEN 0 AND 100000000),
    damage_cents INTEGER NOT NULL DEFAULT 0
        CHECK (damage_cents BETWEEN 0 AND 1000000),
    condition_notes TEXT NOT NULL DEFAULT '',
    damage_approved_by TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (checkout_on > checkin_on),
    CHECK (status NOT IN ('confirmed', 'checked_in', 'checked_out',
                          'no_show')
        OR (confirmed_on IS NOT NULL AND price_cents IS NOT NULL
            AND peak_rate_cents IS NOT NULL
            AND offpeak_rate_cents IS NOT NULL
            AND child_rate_cents IS NOT NULL
            AND dog_rate_cents IS NOT NULL
            AND deposit_cents IS NOT NULL
            AND damage_hold_cents IS NOT NULL
            AND deposit_due_on IS NOT NULL
            AND balance_due_on IS NOT NULL)),
    CHECK (status NOT IN ('checked_in', 'checked_out')
        OR checked_in_on IS NOT NULL),
    CHECK ((status = 'checked_out') = (checked_out_on IS NOT NULL)),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL)),
    CHECK ((status = 'no_show') = (no_show_on IS NOT NULL)),
    CHECK (status NOT IN ('cancelled', 'no_show')
        OR cancel_reason <> ''),
    CHECK (damage_cents = 0 OR status = 'checked_out'),
    CHECK (damage_cents = 0 OR condition_notes <> ''),
    CHECK (checked_out_on IS NULL
        OR (checked_out_on > checkin_on
            AND checked_out_on <= checkout_on)),
    CHECK (reserved_until IS NULL OR reserved_until <= checkin_on)
);
CREATE TABLE camping_payments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    booking_id INTEGER NOT NULL REFERENCES camping_bookings(id),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 1000000000),
    paid_on TEXT NOT NULL,
    method TEXT NOT NULL CHECK (method IN
        ('bank_transfer', 'card', 'cash', 'cheque', 'other')),
    reference TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE camping_turnarounds (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    coach_id INTEGER NOT NULL REFERENCES camping_coaches(id),
    after_booking_id INTEGER REFERENCES camping_bookings(id),
    due_on TEXT NOT NULL,
    status TEXT NOT NULL
        CHECK (status IN ('pending', 'completed', 'cancelled')),
    cleaned INTEGER NOT NULL DEFAULT 0 CHECK (cleaned IN (0, 1)),
    linen_changed INTEGER NOT NULL DEFAULT 0
        CHECK (linen_changed IN (0, 1)),
    gas_checked INTEGER NOT NULL DEFAULT 0 CHECK (gas_checked IN (0, 1)),
    water_checked INTEGER NOT NULL DEFAULT 0
        CHECK (water_checked IN (0, 1)),
    completed_on TEXT,
    completed_by TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (status <> 'completed'
        OR (cleaned = 1 AND linen_changed = 1 AND gas_checked = 1
            AND water_checked = 1 AND completed_by <> '')),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE TABLE camping_closures (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    coach_id INTEGER NOT NULL REFERENCES camping_coaches(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('maintenance', 'repair', 'inspection', 'refurbishment')),
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('active', 'cancelled')),
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on > starts_on),
    CHECK ((status = 'cancelled') = (cancelled_on IS NOT NULL)),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE INDEX idx_camping_coaches_station
    ON camping_coaches(station_id, status);
CREATE INDEX idx_camping_bookings_coach
    ON camping_bookings(coach_id, status, checkin_on, checkout_on);
CREATE INDEX idx_camping_bookings_status
    ON camping_bookings(status, checkin_on);
CREATE INDEX idx_camping_payments_booking
    ON camping_payments(booking_id, paid_on);
CREATE INDEX idx_camping_turnarounds_coach
    ON camping_turnarounds(coach_id, status, due_on);
CREATE INDEX idx_camping_closures_coach
    ON camping_closures(coach_id, status, starts_on, ends_on);
"""

_MIGRATION_82 = """
CREATE TABLE asbestos_surveys (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('management', 'refurbishment', 'demolition')),
    location_kind TEXT NOT NULL CHECK (location_kind IN
        ('station', 'locomotive', 'vehicle', 'structure',
         'building')),
    station_id INTEGER REFERENCES stations(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    structure_id INTEGER REFERENCES structures(id),
    location_label TEXT NOT NULL,
    surveyor TEXT NOT NULL,
    commissioned_by TEXT NOT NULL,
    commissioned_on TEXT NOT NULL,
    started_on TEXT,
    reported_on TEXT,
    report_ref TEXT NOT NULL DEFAULT '',
    closed_on TEXT,
    closed_by TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN
        ('commissioned', 'in_progress', 'reported', 'closed',
         'cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (station_id IS NULL OR location_kind = 'station'),
    CHECK (locomotive_id IS NULL OR location_kind = 'locomotive'),
    CHECK (vehicle_id IS NULL OR location_kind = 'vehicle'),
    CHECK (structure_id IS NULL OR location_kind = 'structure'),
    CHECK (location_kind = 'building'
        OR station_id IS NOT NULL OR locomotive_id IS NOT NULL
        OR vehicle_id IS NOT NULL OR structure_id IS NOT NULL),
    CHECK (location_kind <> 'building'
        OR (station_id IS NULL AND locomotive_id IS NULL
            AND vehicle_id IS NULL AND structure_id IS NULL)),
    CHECK ((status IN ('in_progress', 'reported', 'closed'))
        = (started_on IS NOT NULL)),
    CHECK ((status IN ('reported', 'closed'))
        = (reported_on IS NOT NULL)),
    CHECK (status NOT IN ('reported', 'closed') OR report_ref <> ''),
    CHECK ((status = 'closed') = (closed_on IS NOT NULL)),
    CHECK (status <> 'closed' OR closed_by <> ''),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (started_on IS NULL OR started_on >= commissioned_on),
    CHECK (reported_on IS NULL OR reported_on >= started_on),
    CHECK (closed_on IS NULL OR closed_on >= reported_on)
);
CREATE TABLE asbestos_materials (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    survey_id INTEGER NOT NULL REFERENCES asbestos_surveys(id),
    product_kind TEXT NOT NULL CHECK (product_kind IN
        ('lagging', 'sprayed_coating', 'loose_fill',
         'insulation_board', 'gasket', 'rope_seal', 'cement_sheet',
         'floor_tile', 'textured_coating', 'bitumen_felt')),
    fibre_kind TEXT NOT NULL CHECK (fibre_kind IN
        ('chrysotile', 'amosite', 'crocidolite',
         'unknown_presumed')),
    identification TEXT NOT NULL CHECK (identification IN
        ('confirmed', 'presumed')),
    location_detail TEXT NOT NULL,
    extent_hundredths INTEGER NOT NULL
        CHECK (extent_hundredths BETWEEN 1 AND 100000000),
    extent_unit TEXT NOT NULL CHECK (extent_unit IN
        ('m2', 'm3', 'm', 'item')),
    condition TEXT NOT NULL CHECK (condition IN
        ('good', 'minor_damage', 'damaged', 'badly_damaged')),
    surface_treatment TEXT NOT NULL CHECK (surface_treatment IN
        ('sealed', 'painted', 'unsealed', 'exposed_friable')),
    accessibility TEXT NOT NULL CHECK (accessibility IN
        ('accessible', 'occasional', 'restricted', 'inaccessible')),
    occupancy INTEGER CHECK (occupancy BETWEEN 0 AND 3),
    activity INTEGER CHECK (activity BETWEEN 0 AND 3),
    exposure INTEGER CHECK (exposure BETWEEN 0 AND 3),
    maintenance INTEGER CHECK (maintenance BETWEEN 0 AND 3),
    assessed_on TEXT,
    last_inspected_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('present', 'removed', 'not_asbestos')),
    removed_on TEXT,
    downgraded_on TEXT,
    downgrade_sample_ref TEXT NOT NULL DEFAULT '',
    recorded_by TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((occupancy IS NULL) = (activity IS NULL)),
    CHECK ((occupancy IS NULL) = (exposure IS NULL)),
    CHECK ((occupancy IS NULL) = (maintenance IS NULL)),
    CHECK ((occupancy IS NOT NULL) = (assessed_on IS NOT NULL)),
    CHECK ((status = 'removed') = (removed_on IS NOT NULL)),
    CHECK ((status = 'not_asbestos') = (downgraded_on IS NOT NULL)),
    CHECK (status <> 'not_asbestos' OR downgrade_sample_ref <> ''),
    CHECK (identification <> 'confirmed'
        OR fibre_kind <> 'unknown_presumed'),
    CHECK (last_inspected_on >= created_on)
);
CREATE TABLE asbestos_samples (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    material_id INTEGER NOT NULL REFERENCES asbestos_materials(id),
    sampled_on TEXT NOT NULL,
    sampler TEXT NOT NULL,
    lab_ref TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN
        ('chrysotile', 'amosite', 'crocidolite', 'none_detected')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (material_id, lab_ref)
);
CREATE TABLE asbestos_actions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    material_id INTEGER NOT NULL REFERENCES asbestos_materials(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('monitor', 'encapsulate', 'enclose', 'remove',
         'restrict_access')),
    owner TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('open', 'in_progress', 'done', 'cancelled')),
    started_on TEXT,
    completed_on TEXT,
    completed_by TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    completion_notes TEXT NOT NULL DEFAULT '',
    created_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK ((status = 'done') = (completed_on IS NOT NULL)),
    CHECK (status <> 'done' OR completed_by <> ''),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (started_on IS NULL OR started_on >= created_on),
    CHECK (completed_on IS NULL OR completed_on >= created_on)
);
CREATE TABLE asbestos_reinspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    material_id INTEGER NOT NULL REFERENCES asbestos_materials(id),
    inspected_on TEXT NOT NULL,
    inspector TEXT NOT NULL,
    previous_condition TEXT NOT NULL CHECK (previous_condition IN
        ('good', 'minor_damage', 'damaged', 'badly_damaged')),
    condition TEXT NOT NULL CHECK (condition IN
        ('good', 'minor_damage', 'damaged', 'badly_damaged')),
    surface_treatment TEXT NOT NULL CHECK (surface_treatment IN
        ('sealed', 'painted', 'unsealed', 'exposed_friable')),
    accessibility TEXT NOT NULL CHECK (accessibility IN
        ('accessible', 'occasional', 'restricted', 'inaccessible')),
    occupancy INTEGER CHECK (occupancy BETWEEN 0 AND 3),
    activity INTEGER CHECK (activity BETWEEN 0 AND 3),
    exposure INTEGER CHECK (exposure BETWEEN 0 AND 3),
    maintenance INTEGER CHECK (maintenance BETWEEN 0 AND 3),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((occupancy IS NULL) = (activity IS NULL)),
    CHECK ((occupancy IS NULL) = (exposure IS NULL)),
    CHECK ((occupancy IS NULL) = (maintenance IS NULL))
);
CREATE TABLE asbestos_removals (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    material_id INTEGER NOT NULL REFERENCES asbestos_materials(id),
    contractor TEXT NOT NULL,
    licensed INTEGER NOT NULL DEFAULT 0 CHECK (licensed IN (0, 1)),
    licence_ref TEXT NOT NULL DEFAULT '',
    notified_on TEXT,
    planned_start_on TEXT NOT NULL,
    started_on TEXT,
    completed_on TEXT,
    status TEXT NOT NULL CHECK (status IN
        ('planned', 'in_progress', 'completed', 'cancelled')),
    enclosure INTEGER NOT NULL DEFAULT 0 CHECK (enclosure IN (0, 1)),
    clearance_cert_ref TEXT NOT NULL DEFAULT '',
    air_test_result TEXT CHECK (air_test_result IN ('pass', 'fail')),
    waste_consignment_ref TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents BETWEEN 0 AND 1000000000),
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (licensed = 0 OR licence_ref <> ''),
    CHECK ((status IN ('in_progress', 'completed'))
        = (started_on IS NOT NULL)),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (status <> 'completed' OR clearance_cert_ref <> ''),
    CHECK (status <> 'completed' OR air_test_result = 'pass'),
    CHECK (status <> 'completed' OR waste_consignment_ref <> ''),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (notified_on IS NULL OR notified_on <= planned_start_on),
    CHECK (started_on IS NULL OR started_on >= created_on),
    CHECK (completed_on IS NULL OR completed_on >= started_on)
);
CREATE INDEX idx_asbestos_surveys_status
    ON asbestos_surveys(status, kind, location_kind);
CREATE INDEX idx_asbestos_surveys_station
    ON asbestos_surveys(station_id, status);
CREATE INDEX idx_asbestos_surveys_locomotive
    ON asbestos_surveys(locomotive_id, status);
CREATE INDEX idx_asbestos_surveys_vehicle
    ON asbestos_surveys(vehicle_id, status);
CREATE INDEX idx_asbestos_surveys_structure
    ON asbestos_surveys(structure_id, status);
CREATE INDEX idx_asbestos_materials_survey
    ON asbestos_materials(survey_id, status);
CREATE INDEX idx_asbestos_materials_status
    ON asbestos_materials(status, identification);
CREATE INDEX idx_asbestos_samples_material
    ON asbestos_samples(material_id, sampled_on);
CREATE INDEX idx_asbestos_actions_material
    ON asbestos_actions(material_id, status, due_on);
CREATE INDEX idx_asbestos_actions_due
    ON asbestos_actions(status, due_on);
CREATE INDEX idx_asbestos_reinspections_material
    ON asbestos_reinspections(material_id, inspected_on);
CREATE INDEX idx_asbestos_removals_material
    ON asbestos_removals(material_id, status);
CREATE INDEX idx_asbestos_removals_status
    ON asbestos_removals(status, planned_start_on);
"""

_MIGRATION_83 = """
CREATE TABLE apprentices_programmes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    standard_ref TEXT NOT NULL DEFAULT '',
    level INTEGER NOT NULL CHECK (level BETWEEN 2 AND 5),
    duration_months INTEGER NOT NULL
        CHECK (duration_months BETWEEN 12 AND 60),
    funding_cap_cents INTEGER NOT NULL
        CHECK (funding_cap_cents BETWEEN 1 AND 1000000000),
    otj_percent INTEGER NOT NULL DEFAULT 20
        CHECK (otj_percent BETWEEN 5 AND 50),
    review_interval_weeks INTEGER NOT NULL DEFAULT 12
        CHECK (review_interval_weeks BETWEEN 4 AND 26),
    completion_percent INTEGER NOT NULL DEFAULT 20
        CHECK (completion_percent BETWEEN 10 AND 30),
    required_areas TEXT NOT NULL,
    english_level INTEGER NOT NULL DEFAULT 1
        CHECK (english_level BETWEEN 0 AND 2),
    maths_level INTEGER NOT NULL DEFAULT 1
        CHECK (maths_level BETWEEN 0 AND 2),
    max_epa_attempts INTEGER NOT NULL DEFAULT 3
        CHECK (max_epa_attempts BETWEEN 1 AND 4),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    retired_on TEXT,
    retire_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'retired') = (retired_on IS NOT NULL)),
    CHECK (status <> 'retired' OR retire_reason <> '')
);
CREATE TABLE apprentices_apprentices (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    programme_id INTEGER NOT NULL
        REFERENCES apprentices_programmes(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    mentor_person_id INTEGER REFERENCES people(id),
    employer_name TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN
        ('applied', 'on_programme', 'break_in_learning', 'gateway',
         'end_point_assessment', 'completed', 'withdrawn', 'failed')),
    applied_on TEXT NOT NULL,
    planned_start_on TEXT NOT NULL,
    actual_start_on TEXT,
    effective_duration_months INTEGER NOT NULL
        CHECK (effective_duration_months BETWEEN 12 AND 60),
    funding_cap_cents INTEGER NOT NULL
        CHECK (funding_cap_cents BETWEEN 1 AND 1000000000),
    prior_learning_months INTEGER NOT NULL DEFAULT 0
        CHECK (prior_learning_months BETWEEN 0 AND 48),
    prior_learning_justification TEXT NOT NULL DEFAULT '',
    co_investment_percent INTEGER NOT NULL DEFAULT 5
        CHECK (co_investment_percent BETWEEN 0 AND 100),
    contracted_hours_hundredths INTEGER NOT NULL
        CHECK (contracted_hours_hundredths BETWEEN 400 AND 6000),
    english_level INTEGER CHECK (english_level BETWEEN 0 AND 2),
    maths_level INTEGER CHECK (maths_level BETWEEN 0 AND 2),
    skills_recorded_on TEXT,
    gateway_on TEXT,
    completed_on TEXT,
    certificate_ref TEXT NOT NULL DEFAULT '',
    completion_grade TEXT CHECK (completion_grade IN
        ('pass', 'merit', 'distinction')),
    withdrawn_on TEXT,
    withdrawal_reason TEXT NOT NULL DEFAULT '',
    failed_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (mentor_person_id IS NULL OR mentor_person_id <> person_id),
    CHECK (planned_start_on >= applied_on),
    CHECK (prior_learning_months = 0
        OR prior_learning_justification <> ''),
    CHECK (status = 'withdrawn'
        OR (status <> 'applied') = (actual_start_on IS NOT NULL)),
    CHECK (actual_start_on IS NULL OR actual_start_on >= applied_on),
    CHECK ((status IN ('gateway', 'end_point_assessment',
        'completed', 'failed')) = (gateway_on IS NOT NULL)
        OR status = 'withdrawn'),
    CHECK ((status = 'completed') = (completed_on IS NOT NULL)),
    CHECK (status <> 'completed' OR certificate_ref <> ''),
    CHECK (status <> 'completed' OR completion_grade IS NOT NULL),
    CHECK (status = 'completed' OR completion_grade IS NULL),
    CHECK ((status = 'withdrawn') = (withdrawn_on IS NOT NULL)),
    CHECK (status <> 'withdrawn' OR withdrawal_reason <> ''),
    CHECK ((status = 'failed') = (failed_on IS NOT NULL)),
    CHECK (skills_recorded_on IS NULL
        OR english_level IS NOT NULL OR maths_level IS NOT NULL)
);
CREATE TABLE apprentices_breaks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    apprentice_id INTEGER NOT NULL
        REFERENCES apprentices_apprentices(id),
    started_on TEXT NOT NULL,
    expected_return_on TEXT NOT NULL,
    returned_on TEXT,
    reason TEXT NOT NULL,
    return_notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (expected_return_on > started_on),
    CHECK (returned_on IS NULL OR returned_on > started_on)
);
CREATE UNIQUE INDEX idx_apprentices_breaks_open
    ON apprentices_breaks(apprentice_id) WHERE returned_on IS NULL;
CREATE TABLE apprentices_rotations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    apprentice_id INTEGER NOT NULL
        REFERENCES apprentices_apprentices(id),
    area TEXT NOT NULL CHECK (area IN
        ('boiler_shop', 'machine_shop', 'carriage_wagon',
         'permanent_way', 'signalling', 'electrical', 'fabrication')),
    supervisor_person_id INTEGER NOT NULL REFERENCES people(id),
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    objectives TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'signed_off', 'cancelled')),
    signed_off_on TEXT,
    signed_off_by TEXT NOT NULL DEFAULT '',
    signoff_notes TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on >= starts_on),
    CHECK ((status = 'signed_off') = (signed_off_on IS NOT NULL)),
    CHECK (status <> 'signed_off' OR signed_off_by <> ''),
    CHECK (signed_off_on IS NULL OR signed_off_on >= ends_on),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE TABLE apprentices_reviews (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    apprentice_id INTEGER NOT NULL
        REFERENCES apprentices_apprentices(id),
    reviewer_person_id INTEGER NOT NULL REFERENCES people(id),
    reviewed_on TEXT NOT NULL,
    progress_percent INTEGER NOT NULL
        CHECK (progress_percent BETWEEN 0 AND 100),
    rag TEXT NOT NULL CHECK (rag IN
        ('on_track', 'at_risk', 'off_track')),
    targets TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (apprentice_id, reviewed_on)
);
CREATE TABLE apprentices_otj (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    apprentice_id INTEGER NOT NULL
        REFERENCES apprentices_apprentices(id),
    period_start TEXT NOT NULL,
    contracted_hundredths INTEGER NOT NULL
        CHECK (contracted_hundredths BETWEEN 1 AND 40000),
    otj_hundredths INTEGER NOT NULL
        CHECK (otj_hundredths BETWEEN 0 AND 40000),
    notes TEXT NOT NULL DEFAULT '',
    amended_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (otj_hundredths <= contracted_hundredths),
    UNIQUE (apprentice_id, period_start)
);
CREATE TABLE apprentices_funding (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    apprentice_id INTEGER NOT NULL
        REFERENCES apprentices_apprentices(id),
    kind TEXT NOT NULL CHECK (kind IN ('monthly', 'completion')),
    period_start TEXT,
    instalment_index INTEGER
        CHECK (instalment_index BETWEEN 0 AND 59),
    amount_cents INTEGER NOT NULL
        CHECK (amount_cents BETWEEN 1 AND 1000000000),
    employer_cents INTEGER NOT NULL
        CHECK (employer_cents BETWEEN 0 AND 1000000000),
    levy_cents INTEGER NOT NULL
        CHECK (levy_cents BETWEEN 0 AND 1000000000),
    status TEXT NOT NULL DEFAULT 'claimed' CHECK (status IN
        ('claimed', 'paid', 'reversed')),
    claimed_on TEXT NOT NULL,
    paid_on TEXT,
    payment_ref TEXT NOT NULL DEFAULT '',
    reversed_on TEXT,
    reversal_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (employer_cents + levy_cents = amount_cents),
    CHECK ((kind = 'monthly') = (period_start IS NOT NULL)),
    CHECK ((kind = 'monthly') = (instalment_index IS NOT NULL)),
    CHECK ((status = 'paid') = (paid_on IS NOT NULL)),
    CHECK (status <> 'paid' OR payment_ref <> ''),
    CHECK (paid_on IS NULL OR paid_on >= claimed_on),
    CHECK ((status = 'reversed') = (reversed_on IS NOT NULL)),
    CHECK (status <> 'reversed' OR reversal_reason <> ''),
    CHECK (reversed_on IS NULL OR reversed_on >= claimed_on)
);
CREATE UNIQUE INDEX idx_apprentices_funding_month
    ON apprentices_funding(apprentice_id, period_start)
    WHERE kind = 'monthly' AND status <> 'reversed';
CREATE UNIQUE INDEX idx_apprentices_funding_completion
    ON apprentices_funding(apprentice_id)
    WHERE kind = 'completion' AND status <> 'reversed';
CREATE TABLE apprentices_assessments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    apprentice_id INTEGER NOT NULL
        REFERENCES apprentices_apprentices(id),
    attempt_no INTEGER NOT NULL CHECK (attempt_no BETWEEN 1 AND 4),
    assessor_name TEXT NOT NULL,
    assessor_org TEXT NOT NULL DEFAULT '',
    booked_on TEXT NOT NULL,
    scheduled_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN
        ('booked', 'passed', 'failed', 'cancelled')),
    result TEXT CHECK (result IN
        ('pass', 'merit', 'distinction', 'fail')),
    assessed_on TEXT,
    feedback TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (scheduled_on >= booked_on),
    CHECK ((status IN ('passed', 'failed'))
        = (assessed_on IS NOT NULL)),
    CHECK ((status IN ('passed', 'failed')) = (result IS NOT NULL)),
    CHECK (status <> 'passed' OR result IN
        ('pass', 'merit', 'distinction')),
    CHECK (status <> 'failed' OR result = 'fail'),
    CHECK (assessed_on IS NULL OR assessed_on >= scheduled_on),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE INDEX idx_apprentices_programmes_status
    ON apprentices_programmes(status, level);
CREATE INDEX idx_apprentices_apprentices_programme
    ON apprentices_apprentices(programme_id, status);
CREATE INDEX idx_apprentices_apprentices_person
    ON apprentices_apprentices(person_id, status);
CREATE INDEX idx_apprentices_apprentices_mentor
    ON apprentices_apprentices(mentor_person_id, status);
CREATE INDEX idx_apprentices_breaks_apprentice
    ON apprentices_breaks(apprentice_id, started_on);
CREATE INDEX idx_apprentices_rotations_apprentice
    ON apprentices_rotations(apprentice_id, starts_on);
CREATE INDEX idx_apprentices_reviews_apprentice
    ON apprentices_reviews(apprentice_id, reviewed_on);
CREATE INDEX idx_apprentices_otj_apprentice
    ON apprentices_otj(apprentice_id, period_start);
CREATE INDEX idx_apprentices_funding_apprentice
    ON apprentices_funding(apprentice_id, kind, status);
CREATE INDEX idx_apprentices_assessments_apprentice
    ON apprentices_assessments(apprentice_id, attempt_no);
"""

_MIGRATION_84 = """
-- Lineside drainage: assets placed by section and milepost, the
-- inspections that grade them, clearance jobs, and flood events.
CREATE TABLE drainage_assets (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('culvert', 'ditch', 'catchpit', 'outfall', 'drain_run',
         'siphon')),
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    milepost_m INTEGER NOT NULL CHECK (milepost_m >= 0),
    diameter_mm INTEGER CHECK (diameter_mm BETWEEN 50 AND 10000),
    length_m INTEGER CHECK (length_m BETWEEN 1 AND 100000),
    material TEXT NOT NULL DEFAULT 'brick' CHECK (material IN
        ('brick', 'stone', 'concrete', 'clay', 'plastic', 'iron',
         'earth')),
    condition INTEGER NOT NULL DEFAULT 2
        CHECK (condition BETWEEN 1 AND 5),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (section_id IS NOT NULL OR station_id IS NOT NULL),
    CHECK (kind NOT IN ('culvert', 'siphon')
        OR diameter_mm IS NOT NULL),
    CHECK (kind NOT IN ('ditch', 'drain_run') OR length_m IS NOT NULL)
);
CREATE TABLE drainage_inspections (
    id INTEGER PRIMARY KEY,
    asset_id INTEGER NOT NULL REFERENCES drainage_assets(id),
    inspected_on TEXT NOT NULL,
    inspector TEXT NOT NULL,
    silt_percent INTEGER NOT NULL
        CHECK (silt_percent BETWEEN 0 AND 100),
    condition INTEGER NOT NULL CHECK (condition BETWEEN 1 AND 5),
    findings TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE drainage_jobs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    asset_id INTEGER NOT NULL REFERENCES drainage_assets(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('jetting', 'rodding', 'desilting', 'excavation', 'repair',
         'renewal')),
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'done', 'cancelled')),
    planned_on TEXT NOT NULL,
    completed_on TEXT,
    contractor TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER CHECK (cost_cents >= 0),
    silt_removed_percent INTEGER
        CHECK (silt_removed_percent BETWEEN 0 AND 100),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'done') = (completed_on IS NOT NULL)),
    CHECK (completed_on IS NULL OR completed_on >= planned_on)
);
CREATE TABLE drainage_floods (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    asset_id INTEGER REFERENCES drainage_assets(id),
    section_id INTEGER REFERENCES sections(id),
    reported_on TEXT NOT NULL,
    severity TEXT NOT NULL
        CHECK (severity IN ('minor', 'moderate', 'major')),
    water_depth_mm INTEGER NOT NULL
        CHECK (water_depth_mm BETWEEN 0 AND 10000),
    line_closed_minutes INTEGER NOT NULL DEFAULT 0
        CHECK (line_closed_minutes >= 0),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'resolved')),
    resolved_on TEXT,
    cause TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (asset_id IS NOT NULL OR section_id IS NOT NULL),
    CHECK (severity <> 'major' OR line_closed_minutes > 0),
    CHECK ((status = 'resolved') = (resolved_on IS NOT NULL)),
    CHECK (resolved_on IS NULL OR resolved_on >= reported_on)
);
CREATE INDEX idx_drainage_assets_section
    ON drainage_assets(section_id, milepost_m);
CREATE INDEX idx_drainage_inspections_asset
    ON drainage_inspections(asset_id, inspected_on);
CREATE INDEX idx_drainage_jobs_asset
    ON drainage_jobs(asset_id, status);
CREATE INDEX idx_drainage_floods_section
    ON drainage_floods(section_id, reported_on);
"""

_MIGRATION_85 = """
-- Safeguarding: disclosure checks (one live per person), training,
-- cleared role assignments, and the concern log.
CREATE TABLE safeguarding_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('basic', 'standard', 'enhanced', 'enhanced_barred')),
    barred_lists TEXT NOT NULL DEFAULT 'none' CHECK (barred_lists IN
        ('none', 'children', 'adults', 'both')),
    certificate_no TEXT NOT NULL UNIQUE,
    issued_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'superseded', 'revoked')),
    update_service INTEGER NOT NULL DEFAULT 0
        CHECK (update_service IN (0, 1)),
    revoked_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (expires_on > issued_on),
    CHECK (kind <> 'enhanced_barred' OR barred_lists <> 'none'),
    CHECK (kind NOT IN ('basic', 'standard')
        OR barred_lists = 'none'),
    CHECK (status <> 'revoked' OR revoked_reason <> '')
);
CREATE TABLE safeguarding_training (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    level INTEGER NOT NULL CHECK (level BETWEEN 1 AND 3),
    completed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    provider TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (expires_on > completed_on)
);
CREATE TABLE safeguarding_assignments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN
        ('santa', 'education_lead', 'youth_supervisor',
         'vulnerable_adults_host', 'designated_lead', 'station_host',
         'trustee', 'shop_assistant')),
    starts_on TEXT NOT NULL,
    ends_on TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'ended')),
    end_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on IS NULL OR ends_on >= starts_on)
);
CREATE TABLE safeguarding_concerns (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    subject_person_id INTEGER REFERENCES people(id),
    category TEXT NOT NULL CHECK (category IN
        ('conduct', 'disclosure', 'boundary', 'neglect', 'other')),
    severity TEXT NOT NULL CHECK (severity IN
        ('low', 'medium', 'high', 'critical')),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'referred', 'closed')),
    reported_on TEXT NOT NULL,
    reporter TEXT NOT NULL,
    summary TEXT NOT NULL,
    referred_to TEXT NOT NULL DEFAULT '' CHECK (referred_to IN
        ('', 'local_authority', 'police', 'charity_commission',
         'other')),
    referred_on TEXT,
    closed_on TEXT,
    outcome TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'referred') = (referred_on IS NOT NULL)
        OR status = 'closed'),
    CHECK ((status = 'closed') = (closed_on IS NOT NULL)),
    CHECK (status <> 'closed' OR outcome <> ''),
    CHECK (referred_on IS NULL OR referred_on >= reported_on),
    CHECK (closed_on IS NULL OR closed_on >= reported_on)
);
CREATE INDEX idx_safeguarding_checks_person
    ON safeguarding_checks(person_id, status);
CREATE INDEX idx_safeguarding_training_person
    ON safeguarding_training(person_id, level);
CREATE INDEX idx_safeguarding_assignments_person
    ON safeguarding_assignments(person_id, status);
CREATE INDEX idx_safeguarding_concerns_status
    ON safeguarding_concerns(status, severity);
"""

_MIGRATION_86 = """
-- First aid: AEDs and kits with check intervals, uses that take
-- an AED out of service until its pads are replaced, and the
-- qualified first aiders.
CREATE TABLE firstaid_units (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('aed', 'first_aid_kit', 'burns_kit', 'eyewash')),
    station_id INTEGER REFERENCES stations(id),
    location TEXT NOT NULL,
    serial_no TEXT NOT NULL DEFAULT '',
    pads_expires_on TEXT,
    battery_expires_on TEXT,
    contents_complete_on TEXT,
    status TEXT NOT NULL DEFAULT 'in_service' CHECK (status IN
        ('in_service', 'fault', 'awaiting_pads', 'retired')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (kind <> 'aed' OR (serial_no <> ''
        AND pads_expires_on IS NOT NULL
        AND battery_expires_on IS NOT NULL)),
    CHECK (kind = 'aed' OR (pads_expires_on IS NULL
        AND battery_expires_on IS NULL)),
    CHECK (status <> 'awaiting_pads' OR kind = 'aed')
);
CREATE UNIQUE INDEX idx_firstaid_units_serial
    ON firstaid_units(serial_no) WHERE serial_no <> '';
CREATE TABLE firstaid_checks (
    id INTEGER PRIMARY KEY,
    unit_id INTEGER NOT NULL REFERENCES firstaid_units(id),
    checked_on TEXT NOT NULL,
    checker TEXT NOT NULL,
    result TEXT NOT NULL CHECK (result IN ('ok', 'fault')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result <> 'fault' OR notes <> '')
);
CREATE TABLE firstaid_uses (
    id INTEGER PRIMARY KEY,
    unit_id INTEGER NOT NULL REFERENCES firstaid_units(id),
    used_on TEXT NOT NULL,
    summary TEXT NOT NULL,
    shocks_delivered INTEGER
        CHECK (shocks_delivered BETWEEN 0 AND 100),
    items_taken TEXT NOT NULL DEFAULT '',
    restocked_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (restocked_on IS NULL OR restocked_on >= used_on)
);
CREATE TABLE firstaid_qualifications (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    qualification TEXT NOT NULL CHECK (qualification IN
        ('emergency_first_aid', 'first_aid_at_work', 'paediatric',
         'mental_health')),
    completed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (expires_on > completed_on)
);
CREATE INDEX idx_firstaid_checks_unit
    ON firstaid_checks(unit_id, checked_on);
CREATE INDEX idx_firstaid_uses_unit
    ON firstaid_uses(unit_id, used_on);
CREATE INDEX idx_firstaid_qualifications_person
    ON firstaid_qualifications(person_id, expires_on);
"""

_MIGRATION_87 = """
-- Paintshop: recorded liveries, paint batches with shelf lives,
-- booths that hold one vehicle at a time, and repaint jobs whose
-- stages run in sequence to a signed-off QC.
CREATE TABLE paint_liveries (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    era TEXT NOT NULL DEFAULT '',
    body_colour TEXT NOT NULL,
    lining_colour TEXT NOT NULL DEFAULT '',
    roof_colour TEXT NOT NULL DEFAULT '',
    underframe_colour TEXT NOT NULL DEFAULT '',
    signwriting_text TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN
        ('active', 'retired')),
    created_at TEXT NOT NULL
);
CREATE TABLE paint_batches (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    colour_name TEXT NOT NULL,
    paint_type TEXT NOT NULL CHECK (paint_type IN
        ('primer', 'undercoat', 'topcoat', 'lining', 'varnish')),
    supplier TEXT NOT NULL DEFAULT '',
    received_on TEXT NOT NULL,
    shelf_life_months INTEGER NOT NULL
        CHECK (shelf_life_months BETWEEN 1 AND 120),
    expires_on TEXT NOT NULL,
    volume_ml INTEGER NOT NULL CHECK (volume_ml > 0),
    remaining_ml INTEGER NOT NULL CHECK (remaining_ml >= 0),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    status TEXT NOT NULL DEFAULT 'in_stock' CHECK (status IN
        ('in_stock', 'quarantined', 'empty', 'disposed')),
    created_at TEXT NOT NULL,
    CHECK (expires_on > received_on),
    CHECK (remaining_ml <= volume_ml),
    CHECK (status <> 'empty' OR remaining_ml = 0)
);
CREATE TABLE paint_booths (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    length_m INTEGER NOT NULL CHECK (length_m > 0),
    status TEXT NOT NULL DEFAULT 'in_service' CHECK (status IN
        ('in_service', 'out_of_service')),
    created_at TEXT NOT NULL
);
CREATE TABLE paint_jobs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    vehicle_id INTEGER REFERENCES vehicles(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    livery_id INTEGER NOT NULL REFERENCES paint_liveries(id),
    job_type TEXT NOT NULL CHECK (job_type IN
        ('full_repaint', 'touch_up', 'lining_only', 'signwriting_only')),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'in_progress', 'on_hold', 'completed', 'cancelled')),
    planned_start_on TEXT,
    planned_finish_on TEXT,
    started_on TEXT,
    completed_on TEXT,
    signed_off_by TEXT NOT NULL DEFAULT '',
    estimated_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (estimated_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((vehicle_id IS NULL) <> (locomotive_id IS NULL)),
    CHECK (planned_start_on IS NULL OR planned_finish_on IS NULL
        OR planned_finish_on >= planned_start_on),
    CHECK (status <> 'completed'
        OR (completed_on IS NOT NULL AND signed_off_by <> ''))
);
CREATE TABLE paint_job_stages (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES paint_jobs(id),
    stage TEXT NOT NULL CHECK (stage IN
        ('strip', 'prep', 'primer', 'undercoat', 'topcoat', 'lining',
         'signwriting', 'varnish', 'qc')),
    position INTEGER NOT NULL CHECK (position > 0),
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
        ('pending', 'in_progress', 'done', 'skipped')),
    started_on TEXT,
    finished_on TEXT,
    done_by TEXT NOT NULL DEFAULT '',
    skip_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (job_id, stage),
    UNIQUE (job_id, position),
    CHECK (status <> 'skipped'
        OR (stage IN ('lining', 'signwriting') AND skip_reason <> '')),
    CHECK (status <> 'done' OR finished_on IS NOT NULL),
    CHECK (started_on IS NULL OR finished_on IS NULL
        OR finished_on >= started_on)
);
CREATE TABLE paint_booth_bookings (
    id INTEGER PRIMARY KEY,
    booth_id INTEGER NOT NULL REFERENCES paint_booths(id),
    job_id INTEGER NOT NULL REFERENCES paint_jobs(id),
    from_date TEXT NOT NULL,
    to_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN
        ('booked', 'cancelled', 'completed')),
    created_at TEXT NOT NULL,
    CHECK (to_date >= from_date)
);
CREATE TABLE paint_batch_uses (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES paint_jobs(id),
    batch_id INTEGER NOT NULL REFERENCES paint_batches(id),
    stage TEXT NOT NULL CHECK (stage IN
        ('strip', 'prep', 'primer', 'undercoat', 'topcoat', 'lining',
         'signwriting', 'varnish', 'qc')),
    used_on TEXT NOT NULL,
    volume_ml INTEGER NOT NULL CHECK (volume_ml > 0),
    used_by TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_paint_batches_expiry
    ON paint_batches(status, expires_on);
CREATE INDEX idx_paint_jobs_vehicle
    ON paint_jobs(vehicle_id, status);
CREATE INDEX idx_paint_jobs_locomotive
    ON paint_jobs(locomotive_id, status);
CREATE INDEX idx_paint_job_stages_job
    ON paint_job_stages(job_id, position);
CREATE INDEX idx_paint_booth_bookings_booth
    ON paint_booth_bookings(booth_id, status, from_date, to_date);
CREATE INDEX idx_paint_batch_uses_job
    ON paint_batch_uses(job_id, used_on);
"""

_MIGRATION_88 = """
-- Bothy: volunteer overnight accommodation.  Rooms carry a fire
-- limit that may sit under their bed count and the key deposit a
-- booking copies; a booking holds a bed for [check_in, check_out),
-- optionally tied to the duty shift it serves, and walks booked ->
-- checked_in -> checked_out (or cancelled / no_show).  Cleanings
-- are recorded against the room; dirtiness is derived from the
-- latest checkout against the latest cleaning, never stored.
CREATE TABLE bothy_rooms (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER REFERENCES stations(id),
    max_occupants INTEGER NOT NULL
        CHECK (max_occupants BETWEEN 1 AND 50),
    deposit_cents INTEGER NOT NULL DEFAULT 0
        CHECK (deposit_cents BETWEEN 0 AND 100000),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN
        ('open', 'closed')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE bothy_beds (
    id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES bothy_rooms(id),
    label TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('bunk_lower', 'bunk_upper', 'single', 'double', 'sofa_bed')),
    status TEXT NOT NULL DEFAULT 'in_service' CHECK (status IN
        ('in_service', 'out_of_service')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (room_id, label)
);
CREATE TABLE bothy_bookings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    bed_id INTEGER NOT NULL REFERENCES bothy_beds(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    shift_id INTEGER REFERENCES duty_shifts(id),
    check_in_on TEXT NOT NULL,
    check_out_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN
        ('booked', 'checked_in', 'checked_out', 'cancelled',
         'no_show')),
    deposit_cents INTEGER NOT NULL DEFAULT 0
        CHECK (deposit_cents BETWEEN 0 AND 100000),
    deposit_paid_on TEXT,
    deposit_refunded_on TEXT,
    deduction_cents INTEGER NOT NULL DEFAULT 0
        CHECK (deduction_cents BETWEEN 0 AND deposit_cents),
    deduction_reason TEXT NOT NULL DEFAULT '',
    key_issued_on TEXT,
    key_returned_on TEXT,
    checked_in_on TEXT,
    checked_out_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (check_out_on > check_in_on),
    CHECK (deduction_cents = 0 OR deduction_reason <> ''),
    CHECK (deposit_refunded_on IS NULL
        OR deposit_paid_on IS NOT NULL),
    CHECK (status <> 'checked_in' OR (checked_in_on IS NOT NULL
        AND key_issued_on IS NOT NULL
        AND (deposit_cents = 0 OR deposit_paid_on IS NOT NULL))),
    CHECK (status <> 'checked_out' OR (checked_out_on IS NOT NULL
        AND key_returned_on IS NOT NULL
        AND checked_in_on IS NOT NULL)),
    CHECK (key_returned_on IS NULL OR key_issued_on IS NOT NULL),
    CHECK (checked_out_on IS NULL OR checked_in_on IS NULL
        OR checked_out_on >= checked_in_on)
);
CREATE TABLE bothy_cleanings (
    id INTEGER PRIMARY KEY,
    room_id INTEGER NOT NULL REFERENCES bothy_rooms(id),
    cleaned_on TEXT NOT NULL,
    cleaner TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'turnaround' CHECK (kind IN
        ('turnaround', 'deep')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_bothy_beds_room
    ON bothy_beds(room_id, label);
CREATE INDEX idx_bothy_bookings_bed
    ON bothy_bookings(bed_id, check_in_on, check_out_on);
CREATE INDEX idx_bothy_bookings_person
    ON bothy_bookings(person_id, check_in_on, check_out_on);
CREATE INDEX idx_bothy_bookings_status
    ON bothy_bookings(status, check_in_on);
CREATE INDEX idx_bothy_cleanings_room
    ON bothy_cleanings(room_id, cleaned_on);
"""

_MIGRATION_89 = """
-- Footplate experiences: one participant beside a named instructor
-- on a named locomotive, deposit-then-balance money, refunds by
-- notice.  Payments are their own rows so the money trail survives
-- the session row's running total.
CREATE TABLE footplate_sessions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('steam_driver', 'steam_fireman', 'diesel_cab')),
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    instructor_id INTEGER NOT NULL REFERENCES people(id),
    station_id INTEGER REFERENCES stations(id),
    participant_name TEXT NOT NULL,
    participant_age INTEGER NOT NULL
        CHECK (participant_age BETWEEN 1 AND 120),
    session_on TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 1 AND 1440),
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    refund_cents INTEGER CHECK (refund_cents >= 0),
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN
        ('booked', 'confirmed', 'completed', 'cancelled', 'no_show')),
    briefing_signed INTEGER NOT NULL DEFAULT 0
        CHECK (briefing_signed IN (0, 1)),
    trips INTEGER CHECK (trips BETWEEN 1 AND 50),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (end_min > start_min),
    CHECK (end_min - start_min <= 480),
    CHECK (paid_cents <= price_cents),
    CHECK (refund_cents IS NULL OR refund_cents <= paid_cents),
    CHECK (kind <> 'steam_driver' OR participant_age >= 18),
    CHECK (kind <> 'steam_fireman' OR participant_age >= 16),
    CHECK (kind <> 'diesel_cab' OR participant_age >= 12),
    CHECK (status <> 'completed' OR (briefing_signed = 1
        AND trips IS NOT NULL AND paid_cents = price_cents)),
    CHECK (status <> 'cancelled' OR (refund_cents IS NOT NULL
        AND cancel_reason <> '')),
    CHECK (status <> 'no_show' OR refund_cents = 0)
);
CREATE TABLE footplate_payments (
    id INTEGER PRIMARY KEY,
    session_id INTEGER NOT NULL REFERENCES footplate_sessions(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL CHECK (method IN
        ('cash', 'card', 'transfer', 'voucher')),
    paid_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_footplate_sessions_day
    ON footplate_sessions(session_on, start_min);
CREATE INDEX idx_footplate_sessions_locomotive
    ON footplate_sessions(locomotive_id, session_on);
CREATE INDEX idx_footplate_sessions_instructor
    ON footplate_sessions(instructor_id, session_on);
CREATE INDEX idx_footplate_payments_session
    ON footplate_payments(session_id, paid_on);
"""

_MIGRATION_90 = """
-- Lineside telegraph/telephone circuits: block bells, telephones and
-- telegraph pairs between two stations, measured tests with a
-- derived verdict, and faults that block reliance until restored
-- by a signalling technician.
CREATE TABLE wire_circuits (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('block_bell', 'telephone', 'telegraph', 'omnibus', 'data')),
    station_a_id INTEGER NOT NULL REFERENCES stations(id),
    station_b_id INTEGER NOT NULL REFERENCES stations(id),
    pairs INTEGER NOT NULL DEFAULT 1 CHECK (pairs BETWEEN 1 AND 200),
    spare_pairs INTEGER NOT NULL DEFAULT 0
        CHECK (spare_pairs BETWEEN 0 AND 200),
    status TEXT NOT NULL DEFAULT 'in_use' CHECK (status IN
        ('in_use', 'out_of_use', 'decommissioned')),
    commissioned_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (station_a_id <> station_b_id),
    CHECK (spare_pairs <= pairs)
);
CREATE TABLE wire_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    circuit_id INTEGER NOT NULL REFERENCES wire_circuits(id),
    tester_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    insulation_mohm INTEGER NOT NULL CHECK (insulation_mohm >= 0),
    loop_ohms INTEGER NOT NULL CHECK (loop_ohms >= 0),
    battery_tenths INTEGER NOT NULL DEFAULT 0
        CHECK (battery_tenths >= 0),
    verdict TEXT NOT NULL CHECK (verdict IN ('pass', 'advisory', 'fail')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (verdict <> 'fail' OR note <> '')
);
CREATE TABLE wire_faults (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    circuit_id INTEGER NOT NULL REFERENCES wire_circuits(id),
    incident_id INTEGER REFERENCES incidents(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('open_circuit', 'earth_fault', 'crossed_pair',
         'battery_failure', 'instrument_failure', 'storm_damage',
         'other')),
    severity TEXT NOT NULL
        CHECK (severity IN ('minor', 'major', 'safety')),
    description TEXT NOT NULL,
    reported_on TEXT NOT NULL,
    due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'restored')),
    restored_on TEXT,
    restored_by_id INTEGER REFERENCES people(id),
    restoration_note TEXT NOT NULL DEFAULT '',
    restoration_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (restoration_cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (due_on >= reported_on),
    CHECK (status <> 'restored' OR (restored_on IS NOT NULL
        AND restored_on >= reported_on
        AND restored_by_id IS NOT NULL
        AND restoration_note <> '')),
    CHECK (status <> 'open' OR (restored_on IS NULL
        AND restored_by_id IS NULL))
);
CREATE INDEX idx_wire_circuits_stations
    ON wire_circuits(station_a_id, station_b_id);
CREATE INDEX idx_wire_tests_circuit
    ON wire_tests(circuit_id, on_date);
CREATE INDEX idx_wire_faults_circuit
    ON wire_faults(circuit_id, status, due_on);
"""

_MIGRATION_91 = """
-- Drone flights: registered pilots (the drone_pilot competency
-- joins competencies by the usual rebuild) and requested flights
-- at a station or on a section, approved only by a station master
-- who is not the pilot, never against a timetabled train.
CREATE TABLE competencies_new (
    id INTEGER PRIMARY KEY,
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN ('driver', 'fireman', 'guard',
        'signalman', 'shunter', 'ticket_inspector', 'station_master',
        'fitter', 'structures_examiner', 'signalling_technician',
        'drone_pilot')),
    assessed_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    UNIQUE (person_id, role),
    CHECK (expires_on > assessed_on)
);
INSERT INTO competencies_new SELECT * FROM competencies;
DROP TABLE competencies;
ALTER TABLE competencies_new RENAME TO competencies;
CREATE INDEX idx_competencies_expiry ON competencies(expires_on);
CREATE TABLE drone_pilots (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL UNIQUE REFERENCES people(id),
    operator_ref TEXT NOT NULL,
    commercial INTEGER NOT NULL DEFAULT 0 CHECK (commercial IN (0, 1)),
    insurance_ref TEXT NOT NULL DEFAULT '',
    insurance_expires_on TEXT,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended', 'retired')),
    registered_on TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (commercial = 0 OR (insurance_ref <> ''
        AND insurance_expires_on IS NOT NULL)),
    CHECK (insurance_expires_on IS NULL
        OR insurance_expires_on >= registered_on)
);
CREATE TABLE drone_flights (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    pilot_id INTEGER NOT NULL REFERENCES drone_pilots(id),
    purpose TEXT NOT NULL
        CHECK (purpose IN ('filming', 'inspection', 'survey')),
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    flight_date TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 0 AND 1439),
    max_altitude_m INTEGER NOT NULL
        CHECK (max_altitude_m BETWEEN 1 AND 120),
    min_distance_m INTEGER NOT NULL
        CHECK (min_distance_m BETWEEN 0 AND 1000),
    over_neighbouring_land INTEGER NOT NULL DEFAULT 0
        CHECK (over_neighbouring_land IN (0, 1)),
    landowner_consent INTEGER NOT NULL DEFAULT 0
        CHECK (landowner_consent IN (0, 1)),
    consent_ref TEXT NOT NULL DEFAULT '',
    fee_cents INTEGER NOT NULL DEFAULT 0 CHECK (fee_cents >= 0),
    status TEXT NOT NULL DEFAULT 'requested' CHECK (status IN
        ('requested', 'approved', 'rejected', 'flown', 'cancelled')),
    approver_id INTEGER REFERENCES people(id),
    decided_on TEXT,
    decision_note TEXT NOT NULL DEFAULT '',
    flown_on TEXT,
    outcome_note TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    incident_id INTEGER REFERENCES incidents(id),
    created_at TEXT NOT NULL,
    CHECK ((station_id IS NULL) <> (section_id IS NULL)),
    CHECK (end_min > start_min),
    CHECK (start_min >= 360 AND end_min <= 1260),
    CHECK (over_neighbouring_land = 0
        OR (landowner_consent = 1 AND consent_ref <> '')),
    CHECK (purpose <> 'inspection' OR max_altitude_m <= 60),
    CHECK (purpose <> 'filming' OR min_distance_m >= 30),
    CHECK (purpose <> 'survey' OR min_distance_m >= 15),
    CHECK (purpose <> 'inspection' OR min_distance_m >= 5),
    CHECK (status NOT IN ('approved', 'rejected', 'flown')
        OR (approver_id IS NOT NULL AND decided_on IS NOT NULL)),
    CHECK (status <> 'rejected' OR decision_note <> ''),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK ((status = 'flown') = (flown_on IS NOT NULL)),
    CHECK (status <> 'flown' OR outcome_note <> ''),
    CHECK (flown_on IS NULL OR flown_on >= flight_date)
);
CREATE INDEX idx_drone_pilots_status
    ON drone_pilots(status, insurance_expires_on);
CREATE INDEX idx_drone_flights_pilot
    ON drone_flights(pilot_id, flight_date, start_min);
CREATE INDEX idx_drone_flights_date
    ON drone_flights(flight_date, status);
CREATE INDEX idx_drone_flights_place
    ON drone_flights(station_id, section_id, flight_date);
"""

_MIGRATION_92 = """
-- Guided tours: one scheduled departure led by a named guide from a
-- meeting station, sold by the head to party bookings.  Bookings
-- carry the staged money (quarter deposit, balance before the tour,
-- refunds by notice; full refunds when the railway cancels) and
-- payments are their own rows so the money trail survives each
-- booking row's running total.
CREATE TABLE guided_tours (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('shed_tour', 'signal_box', 'yard_walk')),
    guide_id INTEGER NOT NULL REFERENCES people(id),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    tour_on TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 1 AND 1440),
    capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 15),
    price_per_head_cents INTEGER NOT NULL
        CHECK (price_per_head_cents > 0),
    attended_heads INTEGER CHECK (attended_heads >= 0),
    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN
        ('scheduled', 'confirmed', 'completed', 'cancelled')),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (end_min > start_min),
    CHECK (end_min - start_min <= 240),
    CHECK (kind <> 'shed_tour' OR capacity <= 12),
    CHECK (kind <> 'signal_box' OR capacity <= 6),
    CHECK (kind <> 'yard_walk' OR (capacity <= 15
        AND section_id IS NOT NULL)),
    CHECK (attended_heads IS NULL OR attended_heads <= capacity),
    CHECK (status <> 'completed' OR attended_heads IS NOT NULL),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE TABLE tour_bookings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    tour_id INTEGER NOT NULL REFERENCES guided_tours(id),
    lead_name TEXT NOT NULL,
    party_size INTEGER NOT NULL CHECK (party_size BETWEEN 1 AND 100),
    youngest_age INTEGER NOT NULL
        CHECK (youngest_age BETWEEN 1 AND 120),
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    refund_cents INTEGER CHECK (refund_cents >= 0),
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN
        ('booked', 'confirmed', 'attended', 'cancelled', 'no_show')),
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (paid_cents <= price_cents),
    CHECK (refund_cents IS NULL OR refund_cents <= paid_cents),
    CHECK (status <> 'attended' OR paid_cents = price_cents),
    CHECK (status <> 'cancelled' OR (refund_cents IS NOT NULL
        AND cancel_reason <> '')),
    CHECK (status <> 'no_show' OR refund_cents = 0)
);
CREATE TABLE tour_payments (
    id INTEGER PRIMARY KEY,
    booking_id INTEGER NOT NULL REFERENCES tour_bookings(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL CHECK (method IN
        ('cash', 'card', 'transfer', 'voucher')),
    paid_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_guided_tours_day
    ON guided_tours(tour_on, start_min);
CREATE INDEX idx_guided_tours_guide
    ON guided_tours(guide_id, tour_on);
CREATE INDEX idx_guided_tours_station
    ON guided_tours(station_id, tour_on);
CREATE INDEX idx_tour_bookings_tour
    ON tour_bookings(tour_id, status);
CREATE INDEX idx_tour_payments_booking
    ON tour_payments(booking_id, paid_on);
"""

_MIGRATION_93 = """
-- Period uniform: one catalogue row per kind and size with its
-- replacement cost, deposit and laundry terms; issues to named
-- people against that deposit; payments as their own rows so the
-- money trail survives each issue's running totals; and laundry
-- bundles, because a returned garment is not reissued off the
-- counter.  Shelf availability is derived (stock less issued,
-- in laundry and written off), never stored.
CREATE TABLE uniform_garments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('jacket', 'trousers', 'skirt', 'waistcoat', 'cap', 'tie',
         'blouse', 'overcoat', 'footplate_coat', 'signal_box_coat')),
    size TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    grade TEXT NOT NULL DEFAULT 'good'
        CHECK (grade IN ('new', 'good', 'worn')),
    replacement_cost_cents INTEGER NOT NULL
        CHECK (replacement_cost_cents > 0),
    deposit_cents INTEGER NOT NULL CHECK (deposit_cents >= 0),
    cleaning_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cleaning_cost_cents >= 0),
    cleaning_days INTEGER NOT NULL DEFAULT 3
        CHECK (cleaning_days BETWEEN 0 AND 60),
    stock_qty INTEGER NOT NULL DEFAULT 0 CHECK (stock_qty >= 0),
    written_off_qty INTEGER NOT NULL DEFAULT 0
        CHECK (written_off_qty >= 0),
    reorder_level INTEGER NOT NULL DEFAULT 1 CHECK (reorder_level >= 0),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'retired')),
    created_at TEXT NOT NULL,
    CHECK (deposit_cents <= replacement_cost_cents),
    CHECK (written_off_qty <= stock_qty)
);
CREATE UNIQUE INDEX idx_uniform_garments_kind_size
    ON uniform_garments(kind, size) WHERE status = 'active';
CREATE TABLE uniform_issues (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    garment_id INTEGER NOT NULL REFERENCES uniform_garments(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    issued_on TEXT NOT NULL,
    due_back_on TEXT NOT NULL,
    returned_on TEXT,
    condition_out TEXT NOT NULL
        CHECK (condition_out IN ('new', 'good', 'worn')),
    condition_in TEXT
        CHECK (condition_in IN ('good', 'worn', 'damaged', 'lost')),
    deposit_due_cents INTEGER NOT NULL CHECK (deposit_due_cents >= 0),
    deposit_paid_cents INTEGER NOT NULL DEFAULT 0
        CHECK (deposit_paid_cents >= 0),
    charge_cents INTEGER NOT NULL DEFAULT 0 CHECK (charge_cents >= 0),
    charge_paid_cents INTEGER NOT NULL DEFAULT 0
        CHECK (charge_paid_cents >= 0),
    refund_cents INTEGER CHECK (refund_cents >= 0),
    status TEXT NOT NULL DEFAULT 'issued' CHECK (status IN
        ('issued', 'returned', 'exchanged', 'lost')),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (due_back_on > issued_on),
    CHECK (deposit_paid_cents <= deposit_due_cents),
    CHECK (returned_on IS NULL OR returned_on >= issued_on),
    CHECK ((status = 'issued' AND returned_on IS NULL
            AND condition_in IS NULL AND refund_cents IS NULL)
        OR (status <> 'issued' AND returned_on IS NOT NULL
            AND condition_in IS NOT NULL AND refund_cents IS NOT NULL)),
    CHECK (status <> 'lost' OR condition_in = 'lost'),
    CHECK (status = 'lost' OR condition_in IS NULL
        OR condition_in <> 'lost'),
    CHECK (condition_in IS NULL OR condition_in NOT IN ('good', 'worn')
        OR charge_cents = 0)
);
CREATE TABLE uniform_payments (
    id INTEGER PRIMARY KEY,
    issue_id INTEGER NOT NULL REFERENCES uniform_issues(id),
    kind TEXT NOT NULL CHECK (kind IN ('deposit', 'charge')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL CHECK (method IN
        ('cash', 'card', 'transfer', 'voucher')),
    paid_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE uniform_laundry (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    garment_id INTEGER NOT NULL REFERENCES uniform_garments(id),
    issue_id INTEGER REFERENCES uniform_issues(id),
    sent_on TEXT NOT NULL,
    ready_on TEXT NOT NULL,
    collected_on TEXT,
    cost_cents INTEGER NOT NULL CHECK (cost_cents >= 0),
    status TEXT NOT NULL DEFAULT 'in_laundry'
        CHECK (status IN ('in_laundry', 'collected')),
    created_at TEXT NOT NULL,
    CHECK (ready_on >= sent_on),
    CHECK ((status = 'in_laundry' AND collected_on IS NULL)
        OR (status = 'collected' AND collected_on IS NOT NULL
            AND collected_on >= ready_on))
);
CREATE INDEX idx_uniform_issues_garment
    ON uniform_issues(garment_id, status);
CREATE INDEX idx_uniform_issues_person
    ON uniform_issues(person_id, status);
CREATE INDEX idx_uniform_payments_issue
    ON uniform_payments(issue_id, paid_on);
CREATE INDEX idx_uniform_laundry_garment
    ON uniform_laundry(garment_id, status);
CREATE INDEX idx_uniform_laundry_ready
    ON uniform_laundry(status, ready_on);
"""

_MIGRATION_94 = """
-- Lineside patrols: a route is a stretch of one section between
-- two chainages on a stated side, walked at a stated frequency
-- from an anchor date that generates the due dates.  A patrol is
-- one scheduled walk by a named person; completion records the
-- chainage actually covered, so a partial walk is honest in the
-- book and never meets the due date.  Findings sit at a covered
-- chainage and raise a follow-up action whose due date the
-- severity sets; the action closes only with an evidence note.
CREATE TABLE patrol_routes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    from_chainage_m INTEGER NOT NULL CHECK (from_chainage_m >= 0),
    to_chainage_m INTEGER NOT NULL CHECK (to_chainage_m >= 0),
    side TEXT NOT NULL DEFAULT 'both'
        CHECK (side IN ('up', 'down', 'both')),
    frequency TEXT NOT NULL CHECK (frequency IN
        ('daily', 'weekly', 'fortnightly', 'monthly')),
    anchor_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN
        ('active', 'suspended', 'retired')),
    created_at TEXT NOT NULL,
    CHECK (to_chainage_m - from_chainage_m >= 100)
);
CREATE TABLE patrols (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    route_id INTEGER NOT NULL REFERENCES patrol_routes(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    patrol_on TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 1 AND 1440),
    actual_start_min INTEGER
        CHECK (actual_start_min BETWEEN 0 AND 1439),
    actual_end_min INTEGER CHECK (actual_end_min BETWEEN 1 AND 1440),
    covered_from_m INTEGER CHECK (covered_from_m >= 0),
    covered_to_m INTEGER CHECK (covered_to_m >= 0),
    weather TEXT CHECK (weather IN
        ('clear', 'rain', 'fog', 'wind', 'snow', 'storm')),
    status TEXT NOT NULL DEFAULT 'scheduled' CHECK (status IN
        ('scheduled', 'completed', 'partial', 'missed', 'cancelled')),
    reschedules INTEGER NOT NULL DEFAULT 0
        CHECK (reschedules BETWEEN 0 AND 3),
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (end_min > start_min),
    CHECK (end_min - start_min <= 480),
    CHECK (actual_start_min IS NULL OR actual_end_min IS NOT NULL),
    CHECK (actual_end_min IS NULL OR actual_end_min > actual_start_min),
    CHECK (covered_from_m IS NULL OR covered_to_m > covered_from_m),
    CHECK (status NOT IN ('completed', 'partial')
        OR (actual_start_min IS NOT NULL AND covered_from_m IS NOT NULL
            AND weather IS NOT NULL AND weather <> 'storm')),
    CHECK (status <> 'partial' OR notes <> ''),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE TABLE patrol_findings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    patrol_id INTEGER NOT NULL REFERENCES patrols(id),
    station_id INTEGER REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('fence_breach', 'trespass', 'vegetation', 'litter',
         'structure_damage', 'drainage_blocked', 'sign_damage',
         'none')),
    severity TEXT CHECK (severity IN ('minor', 'major', 'critical')),
    chainage_m INTEGER NOT NULL CHECK (chainage_m >= 0),
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'none') = (severity IS NULL)),
    CHECK (kind NOT IN ('fence_breach', 'structure_damage')
        OR severity IN ('major', 'critical')),
    CHECK (kind = 'none' OR description <> ''),
    UNIQUE (patrol_id, kind, chainage_m)
);
CREATE TABLE patrol_actions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    finding_id INTEGER NOT NULL UNIQUE REFERENCES patrol_findings(id),
    owner_id INTEGER REFERENCES people(id),
    due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'closed')),
    closed_on TEXT,
    evidence TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'closed'
        OR (closed_on IS NOT NULL AND evidence <> '')),
    CHECK (status <> 'open' OR closed_on IS NULL)
);
CREATE INDEX idx_patrol_routes_section
    ON patrol_routes(section_id, status);
CREATE INDEX idx_patrols_route_day
    ON patrols(route_id, patrol_on);
CREATE INDEX idx_patrols_person_day
    ON patrols(person_id, patrol_on);
CREATE INDEX idx_patrols_day_status
    ON patrols(patrol_on, status);
CREATE INDEX idx_patrol_findings_patrol
    ON patrol_findings(patrol_id, chainage_m);
CREATE INDEX idx_patrol_actions_due
    ON patrol_actions(status, due_on);
"""

_MIGRATION_95 = """
-- Visiting locomotives: engines hired in from other railways and
-- owners for galas and events.  A visitor is not home stock, so its
-- identity, papers and insurance live on the agreement itself; the
-- movement bookings, per-section route clearances, running days,
-- damage reports and deposit instalments hang off it as their own
-- rows so the money and safety trail survives the agreement row.
CREATE TABLE visiting_locomotives (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    owner_name TEXT NOT NULL,
    owner_contact TEXT NOT NULL DEFAULT '',
    home_railway TEXT NOT NULL DEFAULT '',
    loco_number TEXT NOT NULL,
    loco_name TEXT,
    loco_class TEXT NOT NULL DEFAULT '',
    kind TEXT NOT NULL CHECK (kind IN ('steam', 'diesel')),
    wheel_arrangement TEXT NOT NULL DEFAULT '',
    weight_kg INTEGER NOT NULL CHECK (weight_kg BETWEEN 1000 AND 300000),
    axle_count INTEGER NOT NULL CHECK (axle_count BETWEEN 2 AND 12),
    length_m INTEGER NOT NULL CHECK (length_m BETWEEN 3 AND 40),
    max_speed_kmh INTEGER NOT NULL CHECK (max_speed_kmh BETWEEN 5 AND 160),
    boiler_cert_expires TEXT,
    exam_due TEXT NOT NULL,
    arrival_on TEXT NOT NULL,
    departure_on TEXT NOT NULL,
    arrived_on TEXT,
    departed_on TEXT,
    transport_mode TEXT NOT NULL CHECK (transport_mode IN
        ('own_power', 'low_loader', 'rail_freight')),
    daily_hire_fee_cents INTEGER NOT NULL
        CHECK (daily_hire_fee_cents > 0),
    planned_running_days INTEGER NOT NULL
        CHECK (planned_running_days >= 1),
    min_running_days INTEGER NOT NULL CHECK (min_running_days >= 0),
    coal_rate_cents_per_kg INTEGER NOT NULL
        CHECK (coal_rate_cents_per_kg >= 0),
    water_rate_cents_per_kl INTEGER NOT NULL
        CHECK (water_rate_cents_per_kl >= 0),
    deposit_cents INTEGER NOT NULL CHECK (deposit_cents >= 0),
    paid_cents INTEGER NOT NULL DEFAULT 0 CHECK (paid_cents >= 0),
    insurer TEXT NOT NULL DEFAULT '',
    policy_ref TEXT NOT NULL DEFAULT '',
    cover_value_cents INTEGER CHECK (cover_value_cents > 0),
    insurance_starts_on TEXT,
    insurance_expires_on TEXT,
    gauged_on TEXT,
    gauging_result TEXT CHECK (gauging_result IN ('passed', 'failed')),
    gauged_by_id INTEGER REFERENCES people(id),
    pilot_id INTEGER REFERENCES people(id),
    pilot_role TEXT CHECK (pilot_role IN ('driver', 'fireman')),
    status TEXT NOT NULL DEFAULT 'agreed' CHECK (status IN
        ('agreed', 'on_site', 'departed', 'settled', 'cancelled')),
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    cancellation_fee_cents INTEGER CHECK (cancellation_fee_cents >= 0),
    refund_due_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refund_due_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK (departure_on >= arrival_on),
    CHECK (planned_running_days
        <= julianday(departure_on) - julianday(arrival_on) + 1),
    CHECK (min_running_days <= planned_running_days),
    CHECK (kind <> 'steam' OR boiler_cert_expires IS NOT NULL),
    CHECK (kind <> 'diesel' OR boiler_cert_expires IS NULL),
    CHECK (arrived_on IS NULL OR arrived_on <= departure_on),
    CHECK (departed_on IS NULL
        OR (arrived_on IS NOT NULL AND departed_on >= arrived_on)),
    CHECK (status <> 'on_site' OR arrived_on IS NOT NULL),
    CHECK (status NOT IN ('departed', 'settled')
        OR departed_on IS NOT NULL),
    CHECK (status <> 'cancelled' OR (cancelled_on IS NOT NULL
        AND cancel_reason <> ''
        AND cancellation_fee_cents IS NOT NULL)),
    CHECK ((insurer = '' AND policy_ref = ''
            AND cover_value_cents IS NULL
            AND insurance_starts_on IS NULL
            AND insurance_expires_on IS NULL)
        OR (insurer <> '' AND policy_ref <> ''
            AND cover_value_cents IS NOT NULL
            AND insurance_starts_on IS NOT NULL
            AND insurance_expires_on IS NOT NULL
            AND insurance_expires_on >= insurance_starts_on)),
    CHECK ((gauged_on IS NULL AND gauging_result IS NULL
            AND gauged_by_id IS NULL)
        OR (gauged_on IS NOT NULL AND gauging_result IS NOT NULL
            AND gauged_by_id IS NOT NULL)),
    CHECK ((pilot_id IS NULL AND pilot_role IS NULL)
        OR (pilot_id IS NOT NULL AND pilot_role IS NOT NULL))
);
CREATE TABLE visiting_movements (
    id INTEGER PRIMARY KEY,
    visit_id INTEGER NOT NULL REFERENCES visiting_locomotives(id),
    direction TEXT NOT NULL CHECK (direction IN ('inbound', 'outbound')),
    mode TEXT NOT NULL CHECK (mode IN
        ('own_power', 'low_loader', 'rail_freight')),
    movement_on TEXT NOT NULL,
    carrier TEXT NOT NULL DEFAULT '',
    reference TEXT NOT NULL DEFAULT '',
    capacity_kg INTEGER CHECK (capacity_kg > 0),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN
        ('booked', 'completed', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (mode <> 'low_loader'
        OR (carrier <> '' AND capacity_kg IS NOT NULL)),
    CHECK (mode <> 'rail_freight' OR reference <> '')
);
CREATE TABLE visiting_clearances (
    id INTEGER PRIMARY KEY,
    visit_id INTEGER NOT NULL REFERENCES visiting_locomotives(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    section_axle_limit_kg INTEGER NOT NULL
        CHECK (section_axle_limit_kg > 0),
    gauging TEXT NOT NULL CHECK (gauging IN
        ('passed', 'restricted', 'failed')),
    speed_cap_kmh INTEGER CHECK (speed_cap_kmh BETWEEN 5 AND 160),
    assessed_by_id INTEGER NOT NULL REFERENCES people(id),
    assessed_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (gauging <> 'restricted' OR speed_cap_kmh IS NOT NULL),
    UNIQUE (visit_id, section_id)
);
CREATE TABLE visiting_running_days (
    id INTEGER PRIMARY KEY,
    visit_id INTEGER NOT NULL REFERENCES visiting_locomotives(id),
    run_on TEXT NOT NULL,
    pilot_id INTEGER REFERENCES people(id),
    coal_kg INTEGER NOT NULL DEFAULT 0 CHECK (coal_kg >= 0),
    water_litres INTEGER NOT NULL DEFAULT 0 CHECK (water_litres >= 0),
    hire_fee_cents INTEGER NOT NULL CHECK (hire_fee_cents > 0),
    coal_cents INTEGER NOT NULL DEFAULT 0 CHECK (coal_cents >= 0),
    water_cents INTEGER NOT NULL DEFAULT 0 CHECK (water_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (visit_id, run_on)
);
CREATE TABLE visiting_damage (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    visit_id INTEGER NOT NULL REFERENCES visiting_locomotives(id),
    occurred_on TEXT NOT NULL,
    description TEXT NOT NULL,
    liability TEXT NOT NULL CHECK (liability IN
        ('railway', 'owner', 'shared')),
    railway_share_percent INTEGER NOT NULL
        CHECK (railway_share_percent BETWEEN 0 AND 100),
    estimated_cost_cents INTEGER NOT NULL
        CHECK (estimated_cost_cents > 0),
    actual_cost_cents INTEGER CHECK (actual_cost_cents >= 0),
    owner_notified_on TEXT,
    resolved_on TEXT,
    status TEXT NOT NULL DEFAULT 'reported' CHECK (status IN
        ('reported', 'notified', 'resolved')),
    created_at TEXT NOT NULL,
    CHECK (liability <> 'railway' OR railway_share_percent = 100),
    CHECK (liability <> 'owner' OR railway_share_percent = 0),
    CHECK (liability <> 'shared'
        OR railway_share_percent BETWEEN 1 AND 99),
    CHECK (status = 'reported' OR owner_notified_on IS NOT NULL),
    CHECK (status <> 'resolved' OR (resolved_on IS NOT NULL
        AND actual_cost_cents IS NOT NULL))
);
CREATE TABLE visiting_payments (
    id INTEGER PRIMARY KEY,
    visit_id INTEGER NOT NULL REFERENCES visiting_locomotives(id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    method TEXT NOT NULL CHECK (method IN
        ('cash', 'card', 'transfer', 'cheque')),
    paid_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_visiting_movements_live
    ON visiting_movements(visit_id, direction)
    WHERE status <> 'cancelled';
CREATE INDEX idx_visiting_locomotives_dates
    ON visiting_locomotives(arrival_on, departure_on, status);
CREATE INDEX idx_visiting_locomotives_engine
    ON visiting_locomotives(owner_name, loco_number, status);
CREATE INDEX idx_visiting_movements_visit
    ON visiting_movements(visit_id, direction, status);
CREATE INDEX idx_visiting_clearances_visit
    ON visiting_clearances(visit_id, section_id);
CREATE INDEX idx_visiting_running_days_visit
    ON visiting_running_days(visit_id, run_on);
CREATE INDEX idx_visiting_damage_visit
    ON visiting_damage(visit_id, status);
CREATE INDEX idx_visiting_payments_visit
    ON visiting_payments(visit_id, paid_on);
"""

_MIGRATION_96 = """
-- Gala weekends: the railway's big set-piece events.  A gala is not
-- a timetable service or a visiting-engine agreement; it is the
-- event that ties them together -- rostered engines (home stock or
-- a visiting locomotive), an intensive gala timetable of section
-- slots, rover ticket products sold against a daily capacity, and
-- the volunteer shifts that staff it.  Each of those hangs off the
-- gala as its own rows so the readiness, capacity and settlement
-- trail survives the gala row itself.
CREATE TABLE galas (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    theme TEXT NOT NULL DEFAULT '',
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN
        ('draft', 'published', 'running', 'closed', 'cancelled')),
    published_on TEXT,
    closed_on TEXT,
    cancelled_on TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on >= starts_on),
    CHECK (julianday(ends_on) - julianday(starts_on) <= 13),
    CHECK (status = 'draft' OR published_on IS NOT NULL
        OR status = 'cancelled'),
    CHECK (status <> 'closed' OR closed_on IS NOT NULL),
    CHECK (status <> 'cancelled' OR (cancelled_on IS NOT NULL
        AND cancel_reason <> ''))
);
CREATE TABLE gala_locomotives (
    id INTEGER PRIMARY KEY,
    gala_id INTEGER NOT NULL REFERENCES galas(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    visiting_id INTEGER REFERENCES visiting_locomotives(id),
    steaming_from TEXT NOT NULL,
    steaming_to TEXT NOT NULL,
    hire_fee_cents INTEGER NOT NULL CHECK (hire_fee_cents >= 0),
    fee_paid_cents INTEGER NOT NULL DEFAULT 0
        CHECK (fee_paid_cents >= 0),
    fee_status TEXT NOT NULL DEFAULT 'unpaid' CHECK (fee_status IN
        ('unpaid', 'paid', 'waived')),
    fee_settled_on TEXT,
    waive_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'rostered' CHECK (status IN
        ('rostered', 'withdrawn')),
    withdrawn_on TEXT,
    withdraw_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (visiting_id IS NULL)),
    CHECK (steaming_to >= steaming_from),
    CHECK (fee_paid_cents <= hire_fee_cents),
    CHECK (fee_status <> 'paid' OR (fee_paid_cents = hire_fee_cents
        AND fee_settled_on IS NOT NULL)),
    CHECK (fee_status <> 'waived' OR (waive_reason <> ''
        AND fee_settled_on IS NOT NULL)),
    CHECK (fee_status <> 'unpaid' OR fee_settled_on IS NULL),
    CHECK (status <> 'withdrawn' OR (withdrawn_on IS NOT NULL
        AND withdraw_reason <> ''))
);
CREATE TABLE gala_slots (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    gala_id INTEGER NOT NULL REFERENCES galas(id),
    gala_loco_id INTEGER NOT NULL REFERENCES gala_locomotives(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    origin_station_id INTEGER REFERENCES stations(id),
    platform INTEGER CHECK (platform BETWEEN 1 AND 20),
    slot_on TEXT NOT NULL,
    depart_min INTEGER NOT NULL CHECK (depart_min BETWEEN 0 AND 1439),
    arrive_min INTEGER NOT NULL CHECK (arrive_min BETWEEN 1 AND 1440),
    direction TEXT NOT NULL CHECK (direction IN ('up', 'down')),
    trailing_kg INTEGER NOT NULL DEFAULT 0 CHECK (trailing_kg >= 0),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (arrive_min > depart_min),
    CHECK ((origin_station_id IS NULL) = (platform IS NULL))
);
CREATE TABLE gala_products (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    gala_id INTEGER NOT NULL REFERENCES galas(id),
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('one_day', 'multi_day', 'family', 'evening')),
    validity_days INTEGER NOT NULL CHECK (validity_days BETWEEN 1 AND 14),
    admissions_per_ticket INTEGER NOT NULL DEFAULT 1
        CHECK (admissions_per_ticket BETWEEN 1 AND 12),
    price_cents INTEGER NOT NULL CHECK (price_cents > 0),
    concession_price_cents INTEGER
        CHECK (concession_price_cents > 0),
    capacity_per_day INTEGER NOT NULL
        CHECK (capacity_per_day BETWEEN 1 AND 100000),
    status TEXT NOT NULL DEFAULT 'on_sale' CHECK (status IN
        ('on_sale', 'withdrawn')),
    created_at TEXT NOT NULL,
    CHECK (kind <> 'one_day' OR validity_days = 1),
    CHECK (kind <> 'evening' OR validity_days = 1),
    CHECK (kind <> 'multi_day' OR validity_days >= 2),
    CHECK (concession_price_cents IS NULL
        OR concession_price_cents < price_cents),
    CHECK (kind <> 'family' OR concession_price_cents IS NULL)
);
CREATE TABLE gala_sales (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    gala_id INTEGER NOT NULL REFERENCES galas(id),
    product_id INTEGER NOT NULL REFERENCES gala_products(id),
    buyer_name TEXT NOT NULL,
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100),
    concession INTEGER NOT NULL DEFAULT 0 CHECK (concession IN (0, 1)),
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents > 0),
    total_cents INTEGER NOT NULL CHECK (total_cents > 0),
    refunded_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refunded_cents >= 0),
    refund_percent INTEGER CHECK (refund_percent BETWEEN 0 AND 100),
    sold_on TEXT NOT NULL,
    refunded_on TEXT,
    checked_in_on TEXT,
    wristband_code TEXT UNIQUE,
    status TEXT NOT NULL DEFAULT 'sold' CHECK (status IN
        ('sold', 'checked_in', 'refunded')),
    created_at TEXT NOT NULL,
    CHECK (valid_to >= valid_from),
    CHECK (total_cents = quantity * unit_price_cents),
    CHECK (refunded_cents <= total_cents),
    CHECK (status <> 'refunded' OR (refunded_on IS NOT NULL
        AND refund_percent IS NOT NULL)),
    CHECK (status <> 'checked_in' OR (checked_in_on IS NOT NULL
        AND wristband_code IS NOT NULL))
);
CREATE TABLE gala_shifts (
    id INTEGER PRIMARY KEY,
    gala_id INTEGER NOT NULL REFERENCES galas(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    station_id INTEGER REFERENCES stations(id),
    role TEXT NOT NULL CHECK (role IN
        ('driver', 'fireman', 'guard', 'signalman', 'shunter',
         'ticket_inspector', 'station_master', 'platform_staff',
         'booking_office', 'catering', 'steward')),
    shift_on TEXT NOT NULL,
    start_min INTEGER NOT NULL CHECK (start_min BETWEEN 0 AND 1439),
    end_min INTEGER NOT NULL CHECK (end_min BETWEEN 1 AND 1440),
    status TEXT NOT NULL DEFAULT 'rostered' CHECK (status IN
        ('rostered', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (end_min > start_min),
    CHECK (end_min - start_min <= 720)
);
CREATE UNIQUE INDEX idx_gala_locomotives_home_live
    ON gala_locomotives(gala_id, locomotive_id)
    WHERE status = 'rostered' AND locomotive_id IS NOT NULL;
CREATE UNIQUE INDEX idx_gala_locomotives_visitor_live
    ON gala_locomotives(gala_id, visiting_id)
    WHERE status = 'rostered' AND visiting_id IS NOT NULL;
CREATE INDEX idx_galas_dates ON galas(starts_on, ends_on, status);
CREATE INDEX idx_gala_locomotives_gala
    ON gala_locomotives(gala_id, status);
CREATE INDEX idx_gala_locomotives_home
    ON gala_locomotives(locomotive_id, steaming_from, steaming_to);
CREATE INDEX idx_gala_locomotives_visitor
    ON gala_locomotives(visiting_id, steaming_from, steaming_to);
CREATE INDEX idx_gala_slots_gala ON gala_slots(gala_id, slot_on, status);
CREATE INDEX idx_gala_slots_section
    ON gala_slots(section_id, slot_on, status);
CREATE INDEX idx_gala_products_gala ON gala_products(gala_id, status);
CREATE INDEX idx_gala_sales_gala ON gala_sales(gala_id, status);
CREATE INDEX idx_gala_sales_product
    ON gala_sales(product_id, valid_from, valid_to, status);
CREATE INDEX idx_gala_shifts_gala ON gala_shifts(gala_id, shift_on, status);
CREATE INDEX idx_gala_shifts_person
    ON gala_shifts(person_id, shift_on, status);
"""

_MIGRATION_97 = """
-- Failed-train rescues: a train has failed in a single-line section
-- and the railway must get a rescue locomotive to it under token or
-- block authority, look after the passengers aboard, detrain them,
-- haul the dead train clear and reopen the line.  The rescue row
-- carries the incident and its lifecycle; authorities, the timeline,
-- detrainments, welfare checks, onward transport, knock-on
-- cancellations and settlement costs hang off it as their own rows
-- so the safety and money trail survives the incident row.  Moments
-- are ISO text 'YYYY-MM-DDTHH:MM' so elapsed-time arithmetic and
-- authority expiry compare lexicographically.
CREATE TABLE rescues (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    service_id INTEGER NOT NULL REFERENCES services(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    chainage_m INTEGER NOT NULL CHECK (chainage_m >= 0),
    cause TEXT NOT NULL CHECK (cause IN
        ('loco_failure', 'vehicle_failure', 'derailment',
         'obstruction', 'medical')),
    description TEXT NOT NULL DEFAULT '',
    reported_at TEXT NOT NULL,
    reported_by_id INTEGER REFERENCES people(id),
    passengers_aboard INTEGER NOT NULL
        CHECK (passengers_aboard BETWEEN 0 AND 2000),
    vulnerable_aboard INTEGER NOT NULL DEFAULT 0
        CHECK (vulnerable_aboard >= 0),
    failed_train_weight_kg INTEGER NOT NULL
        CHECK (failed_train_weight_kg > 0),
    braked_weight_kg INTEGER NOT NULL CHECK (braked_weight_kg >= 0),
    status TEXT NOT NULL DEFAULT 'reported' CHECK (status IN
        ('reported', 'assessed', 'dispatched', 'coupled',
         'hauled_clear', 'line_reopened', 'closed', 'cancelled')),
    assessed_at TEXT,
    assessed_by_id INTEGER REFERENCES people(id),
    assessment_notes TEXT NOT NULL DEFAULT '',
    haul_to_station_id INTEGER REFERENCES stations(id),
    estimated_clear_minutes INTEGER
        CHECK (estimated_clear_minutes BETWEEN 1 AND 2880),
    rescue_loco_id INTEGER REFERENCES locomotives(id),
    driver_id INTEGER REFERENCES people(id),
    fireman_id INTEGER REFERENCES people(id),
    dispatched_at TEXT,
    coupled_at TEXT,
    hauled_clear_at TEXT,
    cleared_to_station_id INTEGER REFERENCES stations(id),
    line_reopened_at TEXT,
    reopened_by_id INTEGER REFERENCES people(id),
    delay_minutes INTEGER CHECK (delay_minutes >= 0),
    closed_at TEXT,
    cancelled_at TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (vulnerable_aboard <= passengers_aboard),
    CHECK (braked_weight_kg <= failed_train_weight_kg),
    CHECK (assessed_at IS NULL OR assessed_at >= reported_at),
    CHECK (dispatched_at IS NULL
        OR (assessed_at IS NOT NULL AND dispatched_at >= assessed_at)),
    CHECK (coupled_at IS NULL
        OR (dispatched_at IS NOT NULL AND coupled_at >= dispatched_at)),
    CHECK (hauled_clear_at IS NULL
        OR (coupled_at IS NOT NULL AND hauled_clear_at >= coupled_at)),
    CHECK (line_reopened_at IS NULL
        OR (hauled_clear_at IS NOT NULL
            AND line_reopened_at >= hauled_clear_at)),
    CHECK (closed_at IS NULL
        OR (line_reopened_at IS NOT NULL AND closed_at >= line_reopened_at)),
    CHECK (status = 'reported' OR status = 'cancelled'
        OR assessed_at IS NOT NULL),
    CHECK (status NOT IN ('dispatched', 'coupled', 'hauled_clear',
            'line_reopened', 'closed')
        OR (rescue_loco_id IS NOT NULL AND driver_id IS NOT NULL
            AND dispatched_at IS NOT NULL)),
    CHECK (status NOT IN ('coupled', 'hauled_clear', 'line_reopened',
            'closed')
        OR coupled_at IS NOT NULL),
    CHECK (status NOT IN ('hauled_clear', 'line_reopened', 'closed')
        OR (hauled_clear_at IS NOT NULL
            AND cleared_to_station_id IS NOT NULL)),
    CHECK (status NOT IN ('line_reopened', 'closed')
        OR (line_reopened_at IS NOT NULL AND reopened_by_id IS NOT NULL
            AND delay_minutes IS NOT NULL)),
    CHECK (status <> 'closed' OR closed_at IS NOT NULL),
    CHECK (status <> 'cancelled'
        OR (cancelled_at IS NOT NULL AND cancel_reason <> ''))
);
CREATE TABLE rescue_authorities (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    rescue_id INTEGER NOT NULL REFERENCES rescues(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    authority_type TEXT NOT NULL CHECK (authority_type IN
        ('token', 'pilotman', 'block')),
    issued_by_id INTEGER NOT NULL REFERENCES people(id),
    issued_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    surrendered_at TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN
        ('active', 'surrendered', 'superseded')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (expires_at > issued_at),
    CHECK (surrendered_at IS NULL OR surrendered_at >= issued_at),
    CHECK (status <> 'surrendered' OR surrendered_at IS NOT NULL),
    CHECK (status = 'surrendered' OR surrendered_at IS NULL)
);
CREATE TABLE rescue_timeline (
    id INTEGER PRIMARY KEY,
    rescue_id INTEGER NOT NULL REFERENCES rescues(id),
    at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('reported', 'assessed', 'authority_issued',
         'authority_surrendered', 'dispatched', 'coupled',
         'hauled_clear', 'line_reopened', 'detrainment',
         'welfare_check', 'transport_booked', 'transport_update',
         'cancellation', 'cost', 'announcement', 'emergency_services',
         'inspection', 'note', 'closed', 'cancelled')),
    summary TEXT NOT NULL,
    delay_minutes INTEGER NOT NULL DEFAULT 0
        CHECK (delay_minutes >= 0),
    recorded_by_id INTEGER REFERENCES people(id),
    created_at TEXT NOT NULL
);
CREATE TABLE rescue_detrainments (
    id INTEGER PRIMARY KEY,
    rescue_id INTEGER NOT NULL REFERENCES rescues(id),
    at TEXT NOT NULL,
    passenger_count INTEGER NOT NULL CHECK (passenger_count > 0),
    vulnerable_count INTEGER NOT NULL DEFAULT 0
        CHECK (vulnerable_count >= 0),
    method TEXT NOT NULL CHECK (method IN
        ('platform', 'lineside', 'ramp', 'ladder', 'transfer_train')),
    destination_station_id INTEGER REFERENCES stations(id),
    supervised_by_id INTEGER REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (vulnerable_count <= passenger_count),
    CHECK (method <> 'platform' OR destination_station_id IS NOT NULL)
);
CREATE TABLE rescue_welfare_checks (
    id INTEGER PRIMARY KEY,
    rescue_id INTEGER NOT NULL REFERENCES rescues(id),
    at TEXT NOT NULL,
    checked_by_id INTEGER NOT NULL REFERENCES people(id),
    passengers_present INTEGER NOT NULL CHECK (passengers_present >= 0),
    water_provided INTEGER NOT NULL DEFAULT 0
        CHECK (water_provided IN (0, 1)),
    food_provided INTEGER NOT NULL DEFAULT 0
        CHECK (food_provided IN (0, 1)),
    medical_needed INTEGER NOT NULL DEFAULT 0
        CHECK (medical_needed IN (0, 1)),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE rescue_transport (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    rescue_id INTEGER NOT NULL REFERENCES rescues(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('bus', 'minibus', 'taxi', 'ambulance')),
    provider TEXT NOT NULL,
    capacity INTEGER NOT NULL CHECK (capacity BETWEEN 1 AND 100),
    reference TEXT NOT NULL DEFAULT '',
    booked_at TEXT NOT NULL,
    departs_at TEXT,
    arrived_at TEXT,
    departed_at TEXT,
    completed_at TEXT,
    passengers_carried INTEGER NOT NULL DEFAULT 0
        CHECK (passengers_carried >= 0),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    status TEXT NOT NULL DEFAULT 'booked' CHECK (status IN
        ('booked', 'arrived', 'departed', 'completed', 'cancelled')),
    created_at TEXT NOT NULL,
    CHECK (passengers_carried <= capacity),
    CHECK (departs_at IS NULL OR departs_at >= booked_at),
    CHECK (arrived_at IS NULL OR arrived_at >= booked_at),
    CHECK (departed_at IS NULL
        OR (arrived_at IS NOT NULL AND departed_at >= arrived_at)),
    CHECK (completed_at IS NULL
        OR (departed_at IS NOT NULL AND completed_at >= departed_at)),
    CHECK (status NOT IN ('arrived', 'departed', 'completed')
        OR arrived_at IS NOT NULL),
    CHECK (status NOT IN ('departed', 'completed')
        OR departed_at IS NOT NULL),
    CHECK (status <> 'completed' OR completed_at IS NOT NULL)
);
CREATE TABLE rescue_cancellations (
    id INTEGER PRIMARY KEY,
    rescue_id INTEGER NOT NULL REFERENCES rescues(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    passengers_affected INTEGER NOT NULL DEFAULT 0
        CHECK (passengers_affected >= 0),
    refund_liability_cents INTEGER NOT NULL DEFAULT 0
        CHECK (refund_liability_cents >= 0),
    recorded_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (rescue_id, service_id)
);
CREATE TABLE rescue_costs (
    id INTEGER PRIMARY KEY,
    rescue_id INTEGER NOT NULL REFERENCES rescues(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('coal', 'crew', 'compensation_vouchers', 'infrastructure',
         'other')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    coal_kg INTEGER CHECK (coal_kg > 0),
    crew_minutes INTEGER CHECK (crew_minutes > 0),
    vouchers_issued INTEGER CHECK (vouchers_issued > 0),
    incurred_on TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (kind = 'coal' OR coal_kg IS NULL),
    CHECK (kind <> 'coal' OR coal_kg IS NOT NULL),
    CHECK (kind = 'crew' OR crew_minutes IS NULL),
    CHECK (kind <> 'crew' OR crew_minutes IS NOT NULL),
    CHECK (kind = 'compensation_vouchers' OR vouchers_issued IS NULL),
    CHECK (kind <> 'compensation_vouchers'
        OR vouchers_issued IS NOT NULL)
);
CREATE UNIQUE INDEX idx_rescues_live_service
    ON rescues(service_id)
    WHERE status NOT IN ('closed', 'cancelled');
CREATE UNIQUE INDEX idx_rescues_live_section
    ON rescues(section_id)
    WHERE status NOT IN ('closed', 'cancelled');
CREATE UNIQUE INDEX idx_rescues_live_loco
    ON rescues(rescue_loco_id)
    WHERE rescue_loco_id IS NOT NULL
        AND status NOT IN ('closed', 'cancelled');
CREATE UNIQUE INDEX idx_rescue_authorities_active
    ON rescue_authorities(rescue_id) WHERE status = 'active';
CREATE INDEX idx_rescues_status ON rescues(status, reported_at);
CREATE INDEX idx_rescue_authorities_rescue
    ON rescue_authorities(rescue_id, status);
CREATE INDEX idx_rescue_timeline_rescue ON rescue_timeline(rescue_id, at);
CREATE INDEX idx_rescue_detrainments_rescue
    ON rescue_detrainments(rescue_id, at);
CREATE INDEX idx_rescue_welfare_rescue
    ON rescue_welfare_checks(rescue_id, at);
CREATE INDEX idx_rescue_transport_rescue
    ON rescue_transport(rescue_id, status);
CREATE INDEX idx_rescue_cancellations_rescue
    ON rescue_cancellations(rescue_id, service_id);
CREATE INDEX idx_rescue_costs_rescue ON rescue_costs(rescue_id, kind);
"""

# Migration 98 -- low-adhesion / leaf-fall management.
# Install notes (for the round that lands this draft):
#   * paste the _MIGRATION_98 assignment below into schema.py after
#     _MIGRATION_98, and add "(98, _MIGRATION_98)," to MIGRATIONS;
#   * append these names to TABLES, after the rescue tables and
#     before "audit_log": "adhesion_reports", "adhesion_restrictions",
#     "adhesion_treatments", "adhesion_sander_checks", "adhesion_delays";
#   * update the migration/table-inventory assertions in the tests.

_MIGRATION_98 = """
-- Low-adhesion / leaf-fall management: a driver or signalman reports
-- poor adhesion on a section, operations assess it and impose a
-- temporary speed restriction, a sandite/railhead treatment run is
-- planned and completed by a fit locomotive whose sanders have been
-- checked, and a retest or inspection clears the report and lifts
-- the restriction.  Sander checks hang off the locomotive (they gate
-- treatment runs and outlive any one report); delay attribution
-- hangs off the report, section and service so totals per section
-- and season survive closure.  Moments are ISO text
-- 'YYYY-MM-DDTHH:MM' so window overlap, expiry and overdue checks
-- compare lexicographically.  Money is integer cents; gel is integer
-- millilitres so treatment quantities and costs are exact.
CREATE TABLE adhesion_reports (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    service_id INTEGER REFERENCES services(id),
    reported_by_id INTEGER REFERENCES people(id),
    reported_at TEXT NOT NULL,
    condition TEXT NOT NULL CHECK (condition IN
        ('leaf_mulch', 'frost', 'grease', 'dew', 'ice', 'drizzle')),
    severity TEXT NOT NULL CHECK (severity IN
        ('minor', 'moderate', 'severe')),
    effect TEXT NOT NULL CHECK (effect IN
        ('wheelslip', 'wheelslide', 'both', 'none')),
    chainage_m INTEGER CHECK (chainage_m >= 0),
    overrun_m INTEGER NOT NULL DEFAULT 0 CHECK (overrun_m >= 0),
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'reported' CHECK (status IN
        ('reported', 'assessed', 'restricted', 'treated', 'cleared',
         'closed', 'cancelled')),
    assessed_at TEXT,
    assessed_by_id INTEGER REFERENCES people(id),
    assessment_notes TEXT NOT NULL DEFAULT '',
    restriction_required INTEGER CHECK (restriction_required IN (0, 1)),
    recommended_max_kmh INTEGER
        CHECK (recommended_max_kmh BETWEEN 5 AND 160),
    last_retest_at TEXT,
    last_retest_by_id INTEGER REFERENCES people(id),
    last_retest_kind TEXT CHECK (last_retest_kind IN
        ('retest_run', 'inspection')),
    last_retest_passed INTEGER CHECK (last_retest_passed IN (0, 1)),
    retest_count INTEGER NOT NULL DEFAULT 0 CHECK (retest_count >= 0),
    cleared_at TEXT,
    closed_at TEXT,
    cancelled_at TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (effect = 'wheelslide' OR effect = 'both' OR overrun_m = 0),
    CHECK (assessed_at IS NULL OR assessed_at >= reported_at),
    CHECK (last_retest_at IS NULL OR last_retest_at >= reported_at),
    CHECK ((last_retest_at IS NULL) = (last_retest_passed IS NULL)),
    CHECK (cleared_at IS NULL
        OR (assessed_at IS NOT NULL AND cleared_at >= assessed_at)),
    CHECK (closed_at IS NULL
        OR (cleared_at IS NOT NULL AND closed_at >= cleared_at)),
    CHECK (status = 'reported' OR status = 'cancelled'
        OR assessed_at IS NOT NULL),
    CHECK (status NOT IN ('restricted', 'treated')
        OR restriction_required = 1),
    CHECK (status NOT IN ('cleared', 'closed')
        OR (cleared_at IS NOT NULL AND last_retest_passed = 1)),
    CHECK (status <> 'closed' OR closed_at IS NOT NULL),
    CHECK (status <> 'cancelled'
        OR (cancelled_at IS NOT NULL AND cancel_reason <> ''))
);
CREATE TABLE adhesion_restrictions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    report_id INTEGER NOT NULL REFERENCES adhesion_reports(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    max_speed_kmh INTEGER NOT NULL CHECK (max_speed_kmh BETWEEN 5 AND 160),
    line_speed_kmh INTEGER NOT NULL CHECK (line_speed_kmh BETWEEN 5 AND 160),
    imposed_at TEXT NOT NULL,
    imposed_by_id INTEGER NOT NULL REFERENCES people(id),
    valid_from TEXT NOT NULL,
    valid_until TEXT NOT NULL,
    lifted_at TEXT,
    lifted_by_id INTEGER REFERENCES people(id),
    superseded_at TEXT,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN
        ('active', 'superseded', 'lifted')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (max_speed_kmh < line_speed_kmh),
    CHECK (valid_until > valid_from),
    CHECK (valid_from >= imposed_at),
    CHECK (lifted_at IS NULL OR lifted_at >= imposed_at),
    CHECK (superseded_at IS NULL OR superseded_at >= imposed_at),
    CHECK (status <> 'lifted'
        OR (lifted_at IS NOT NULL AND lifted_by_id IS NOT NULL)),
    CHECK (status = 'lifted' OR lifted_at IS NULL),
    CHECK (status <> 'superseded' OR superseded_at IS NOT NULL),
    CHECK (status = 'superseded' OR superseded_at IS NULL)
);
CREATE TABLE adhesion_sander_checks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    checked_by_id INTEGER NOT NULL REFERENCES people(id),
    checked_at TEXT NOT NULL,
    sand_level_pct_before INTEGER NOT NULL
        CHECK (sand_level_pct_before BETWEEN 0 AND 100),
    sand_level_pct_after INTEGER NOT NULL
        CHECK (sand_level_pct_after BETWEEN 0 AND 100),
    nozzle_test TEXT NOT NULL CHECK (nozzle_test IN ('pass', 'fail')),
    refilled_kg INTEGER NOT NULL DEFAULT 0 CHECK (refilled_kg >= 0),
    result TEXT NOT NULL CHECK (result IN ('passed', 'failed')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (sand_level_pct_after >= sand_level_pct_before),
    CHECK (result = 'passed'
        OR nozzle_test = 'fail' OR sand_level_pct_after < 25),
    CHECK (result = 'failed'
        OR (nozzle_test = 'pass' AND sand_level_pct_after >= 25)),
    UNIQUE (locomotive_id, checked_at)
);
CREATE TABLE adhesion_treatments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    report_id INTEGER NOT NULL REFERENCES adhesion_reports(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    driver_id INTEGER NOT NULL REFERENCES people(id),
    fireman_id INTEGER REFERENCES people(id),
    planned_at TEXT NOT NULL,
    completed_at TEXT,
    cancelled_at TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'completed', 'cancelled')),
    section_length_m INTEGER NOT NULL CHECK (section_length_m > 0),
    gel_rate_ml_per_100m INTEGER NOT NULL
        CHECK (gel_rate_ml_per_100m BETWEEN 1 AND 5000),
    planned_gel_ml INTEGER NOT NULL CHECK (planned_gel_ml > 0),
    gel_used_ml INTEGER CHECK (gel_used_ml > 0),
    duration_minutes INTEGER CHECK (duration_minutes BETWEEN 1 AND 1440),
    gel_price_cents_per_litre INTEGER NOT NULL
        CHECK (gel_price_cents_per_litre >= 0),
    loco_rate_cents_per_hour INTEGER NOT NULL
        CHECK (loco_rate_cents_per_hour >= 0),
    gel_cost_cents INTEGER CHECK (gel_cost_cents >= 0),
    loco_cost_cents INTEGER CHECK (loco_cost_cents >= 0),
    total_cost_cents INTEGER CHECK (total_cost_cents >= 0),
    sander_check_id INTEGER REFERENCES adhesion_sander_checks(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (completed_at IS NULL OR completed_at >= planned_at),
    CHECK (driver_id <> fireman_id OR fireman_id IS NULL),
    CHECK (status <> 'completed'
        OR (completed_at IS NOT NULL AND gel_used_ml IS NOT NULL
            AND duration_minutes IS NOT NULL
            AND gel_cost_cents IS NOT NULL
            AND loco_cost_cents IS NOT NULL
            AND total_cost_cents IS NOT NULL)),
    CHECK (status = 'completed' OR completed_at IS NULL),
    CHECK (total_cost_cents IS NULL
        OR total_cost_cents = gel_cost_cents + loco_cost_cents),
    CHECK (status <> 'cancelled'
        OR (cancelled_at IS NOT NULL AND cancel_reason <> ''))
);
CREATE TABLE adhesion_delays (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    report_id INTEGER REFERENCES adhesion_reports(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    service_id INTEGER NOT NULL REFERENCES services(id),
    delay_minutes INTEGER NOT NULL CHECK (delay_minutes BETWEEN 1 AND 600),
    cause TEXT NOT NULL CHECK (cause IN
        ('wheelslip', 'wheelslide', 'cautious_running', 'restriction',
         'treatment_possession')),
    recorded_at TEXT NOT NULL,
    recorded_by_id INTEGER REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (service_id, section_id)
);
CREATE UNIQUE INDEX idx_adhesion_treatments_planned_report
    ON adhesion_treatments(report_id) WHERE status = 'planned';
CREATE UNIQUE INDEX idx_adhesion_treatments_planned_loco
    ON adhesion_treatments(locomotive_id) WHERE status = 'planned';
CREATE INDEX idx_adhesion_reports_status
    ON adhesion_reports(status, reported_at);
CREATE INDEX idx_adhesion_reports_section
    ON adhesion_reports(section_id, status);
CREATE INDEX idx_adhesion_restrictions_section
    ON adhesion_restrictions(section_id, status, valid_from, valid_until);
CREATE INDEX idx_adhesion_restrictions_report
    ON adhesion_restrictions(report_id, status);
CREATE INDEX idx_adhesion_treatments_report
    ON adhesion_treatments(report_id, status);
CREATE INDEX idx_adhesion_treatments_loco
    ON adhesion_treatments(locomotive_id, status);
CREATE INDEX idx_adhesion_sander_loco
    ON adhesion_sander_checks(locomotive_id, checked_at);
CREATE INDEX idx_adhesion_delays_section
    ON adhesion_delays(section_id, recorded_at);
CREATE INDEX idx_adhesion_delays_report
    ON adhesion_delays(report_id);
"""

_MIGRATION_99 = """
-- Boiler washout jobs and boiler-water treatment: the full job sheet
-- behind the shed book's one-line washout record.  A job is planned
-- against a steam locomotive, drained cold, plugs out, washed,
-- inspected (findings hang off the job, critical ones raising
-- maintenance defects), refilled, steam-tested and returned to
-- service; returning writes the boiler_washouts row the steamings
-- cycle counts from, so the two books can never disagree.  Water
-- tests are the boiler's own samples (TDS, pH, hardness, treatment
-- dose), not the water-column feed samples: consecutive out-of-spec
-- tests shorten the washout interval.  Moments are ISO text
-- 'YYYY-MM-DDTHH:MM' so stage order and minimum cooling/soak/steam
-- durations compare lexicographically; money is integer cents, pH
-- and scale thickness are integer tenths.
CREATE TABLE washout_jobs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'drained', 'plugs_removed', 'washed', 'inspected',
         'refilled', 'steam_tested', 'returned_to_service',
         'cancelled')),
    planned_for TEXT NOT NULL,
    planned_at TEXT NOT NULL,
    planned_by_id INTEGER NOT NULL REFERENCES people(id),
    lead_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL DEFAULT '',
    steaming_days_at_plan INTEGER
        CHECK (steaming_days_at_plan >= 0),
    calendar_days_at_plan INTEGER
        CHECK (calendar_days_at_plan >= 0),
    steaming_limit_at_plan INTEGER NOT NULL
        CHECK (steaming_limit_at_plan BETWEEN 1 AND 366),
    calendar_limit_at_plan INTEGER NOT NULL
        CHECK (calendar_limit_at_plan BETWEEN 1 AND 366),
    drained_at TEXT,
    drained_by_id INTEGER REFERENCES people(id),
    plugs_removed_at TEXT,
    plugs_removed_by_id INTEGER REFERENCES people(id),
    washed_at TEXT,
    washed_by_id INTEGER REFERENCES people(id),
    inspected_at TEXT,
    inspected_by_id INTEGER REFERENCES people(id),
    refilled_at TEXT,
    refilled_by_id INTEGER REFERENCES people(id),
    steam_tested_at TEXT,
    steam_tested_by_id INTEGER REFERENCES people(id),
    steam_test_pressure_psi INTEGER
        CHECK (steam_test_pressure_psi BETWEEN 1 AND 400),
    steam_test_attempts INTEGER NOT NULL DEFAULT 0
        CHECK (steam_test_attempts >= 0),
    returned_at TEXT,
    returned_by_id INTEGER REFERENCES people(id),
    cancelled_at TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (planned_for >= substr(planned_at, 1, 10)),
    CHECK (drained_at IS NULL
        OR substr(drained_at, 1, 10) >= planned_for),
    CHECK (plugs_removed_at IS NULL
        OR (drained_at IS NOT NULL
            AND plugs_removed_at >= drained_at)),
    CHECK (washed_at IS NULL
        OR (plugs_removed_at IS NOT NULL
            AND washed_at >= plugs_removed_at)),
    CHECK (inspected_at IS NULL
        OR (washed_at IS NOT NULL AND inspected_at >= washed_at)),
    CHECK (refilled_at IS NULL
        OR (inspected_at IS NOT NULL
            AND refilled_at >= inspected_at)),
    CHECK (steam_tested_at IS NULL
        OR (refilled_at IS NOT NULL
            AND steam_tested_at >= refilled_at)),
    CHECK (returned_at IS NULL
        OR (steam_tested_at IS NOT NULL
            AND returned_at >= steam_tested_at)),
    CHECK (status NOT IN ('drained', 'plugs_removed', 'washed',
            'inspected', 'refilled', 'steam_tested',
            'returned_to_service')
        OR (drained_at IS NOT NULL AND drained_by_id IS NOT NULL)),
    CHECK (status NOT IN ('plugs_removed', 'washed', 'inspected',
            'refilled', 'steam_tested', 'returned_to_service')
        OR (plugs_removed_at IS NOT NULL
            AND plugs_removed_by_id IS NOT NULL)),
    CHECK (status NOT IN ('washed', 'inspected', 'refilled',
            'steam_tested', 'returned_to_service')
        OR (washed_at IS NOT NULL AND washed_by_id IS NOT NULL)),
    CHECK (status NOT IN ('inspected', 'refilled', 'steam_tested',
            'returned_to_service')
        OR (inspected_at IS NOT NULL
            AND inspected_by_id IS NOT NULL)),
    CHECK (status NOT IN ('refilled', 'steam_tested',
            'returned_to_service')
        OR (refilled_at IS NOT NULL AND refilled_by_id IS NOT NULL)),
    CHECK (status NOT IN ('steam_tested', 'returned_to_service')
        OR (steam_tested_at IS NOT NULL
            AND steam_tested_by_id IS NOT NULL
            AND steam_test_pressure_psi IS NOT NULL
            AND steam_test_attempts >= 1)),
    CHECK (status <> 'returned_to_service'
        OR (returned_at IS NOT NULL AND returned_by_id IS NOT NULL)),
    CHECK (status <> 'cancelled'
        OR (cancelled_at IS NOT NULL AND cancel_reason <> ''
            AND drained_at IS NULL))
);
CREATE TABLE washout_stages (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES washout_jobs(id),
    at TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN
        ('planned', 'drained', 'plugs_removed', 'washed',
         'inspected', 'refilled', 'steam_tested',
         'steam_test_failed', 'returned_to_service', 'cancelled',
         'finding', 'finding_resolved', 'water_test', 'cost',
         'note')),
    summary TEXT NOT NULL,
    by_id INTEGER REFERENCES people(id),
    created_at TEXT NOT NULL
);
CREATE TABLE washout_findings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    job_id INTEGER NOT NULL REFERENCES washout_jobs(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('scale', 'tube_leak', 'stay_leak', 'fusible_plug',
         'mudhole_door', 'other')),
    severity TEXT NOT NULL CHECK (severity IN
        ('minor', 'major', 'critical')),
    scale_mm_tenths INTEGER
        CHECK (scale_mm_tenths BETWEEN 0 AND 500),
    description TEXT NOT NULL,
    found_at TEXT NOT NULL,
    found_by_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN
        ('open', 'resolved')),
    resolved_at TEXT,
    resolved_by_id INTEGER REFERENCES people(id),
    resolution TEXT NOT NULL DEFAULT '',
    defect_id INTEGER REFERENCES defects(id),
    created_at TEXT NOT NULL,
    CHECK ((kind = 'scale') = (scale_mm_tenths IS NOT NULL)),
    CHECK (status <> 'resolved'
        OR (resolved_at IS NOT NULL AND resolved_by_id IS NOT NULL
            AND resolution <> '' AND resolved_at >= found_at)),
    CHECK (status = 'resolved' OR resolved_at IS NULL)
);
CREATE TABLE washout_water_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    job_id INTEGER REFERENCES washout_jobs(id),
    tested_at TEXT NOT NULL,
    tested_by_id INTEGER NOT NULL REFERENCES people(id),
    sample_point TEXT NOT NULL CHECK (sample_point IN
        ('boiler', 'feed', 'tender')),
    tds_ppm INTEGER NOT NULL CHECK (tds_ppm BETWEEN 0 AND 20000),
    ph_tenths INTEGER NOT NULL CHECK (ph_tenths BETWEEN 0 AND 140),
    hardness_mg_l INTEGER NOT NULL
        CHECK (hardness_mg_l BETWEEN 0 AND 2000),
    chemical TEXT NOT NULL DEFAULT '',
    dose_g INTEGER NOT NULL DEFAULT 0 CHECK (dose_g >= 0),
    verdict TEXT NOT NULL CHECK (verdict IN
        ('in_spec', 'warning', 'out_of_spec')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (dose_g = 0 OR chemical <> ''),
    CHECK (chemical = '' OR dose_g > 0)
);
CREATE TABLE washout_costs (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL REFERENCES washout_jobs(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('labour', 'chemicals', 'water', 'other')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    labour_minutes INTEGER CHECK (labour_minutes > 0),
    rate_cents_per_hour INTEGER CHECK (rate_cents_per_hour >= 0),
    chemical_kg_tenths INTEGER CHECK (chemical_kg_tenths > 0),
    price_cents_per_kg INTEGER CHECK (price_cents_per_kg >= 0),
    water_litres INTEGER CHECK (water_litres > 0),
    price_cents_per_kl INTEGER CHECK (price_cents_per_kl >= 0),
    incurred_on TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'labour')
        = (labour_minutes IS NOT NULL
            AND rate_cents_per_hour IS NOT NULL)),
    CHECK (kind = 'labour'
        OR (labour_minutes IS NULL AND rate_cents_per_hour IS NULL)),
    CHECK ((kind = 'chemicals')
        = (chemical_kg_tenths IS NOT NULL
            AND price_cents_per_kg IS NOT NULL)),
    CHECK (kind = 'chemicals'
        OR (chemical_kg_tenths IS NULL
            AND price_cents_per_kg IS NULL)),
    CHECK ((kind = 'water')
        = (water_litres IS NOT NULL
            AND price_cents_per_kl IS NOT NULL)),
    CHECK (kind = 'water'
        OR (water_litres IS NULL AND price_cents_per_kl IS NULL))
);
CREATE UNIQUE INDEX idx_washout_jobs_live_loco
    ON washout_jobs(locomotive_id)
    WHERE status NOT IN ('returned_to_service', 'cancelled');
CREATE INDEX idx_washout_jobs_status
    ON washout_jobs(status, planned_for);
CREATE INDEX idx_washout_jobs_loco
    ON washout_jobs(locomotive_id, planned_at);
CREATE INDEX idx_washout_stages_job ON washout_stages(job_id, at);
CREATE INDEX idx_washout_findings_job
    ON washout_findings(job_id, status);
CREATE INDEX idx_washout_water_loco
    ON washout_water_tests(locomotive_id, tested_at);
CREATE INDEX idx_washout_water_job ON washout_water_tests(job_id);
CREATE INDEX idx_washout_costs_job ON washout_costs(job_id, kind);
"""

_MIGRATION_100 = """
-- Loading-gauge and structure-gauge clearance management.  A
-- gauging profile is one locomotive's or vehicle's measured
-- envelope: half-width points at heights above rail, plus sway and
-- bounce allowances, approved by a structures examiner who did not
-- measure it; approving a new profile supersedes the asset's old
-- one.  A clearance is one lineside obstruction (platform edge,
-- bridge, tunnel, signal, lineside structure) surveyed as
-- clearance-from-centreline points at heights, with an optional
-- soffit height, a survey date and a re-survey due date; track work
-- pulls the due date in and a foul finding invalidates the survey.
-- An assessment sets one approved profile against every current
-- clearance on a section (and at its end stations) and stores the
-- derived worst margin per clearance and overall: clear, restricted
-- with a speed cap, foul (prohibited), or unknown when nothing has
-- been surveyed.  Assessments go stale when the profile, a
-- clearance or the track changes under them.  A gauging run is the
-- physical proof: a vehicle or locomotive carrying a gauging frame
-- over a section, with findings; contact or a negative margin is
-- foul, raises a maintenance defect and invalidates the clearance
-- it struck.  Manual restrictions sit beside the derived verdicts
-- in the register other work consults.  All dimensions are integer
-- millimetres, speeds integer km/h, money integer cents, moments
-- ISO text 'YYYY-MM-DDTHH:MM' so ordering compares lexicographically.
CREATE TABLE gauging_profiles (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN
        ('draft', 'active', 'superseded', 'withdrawn')),
    sway_mm INTEGER NOT NULL CHECK (sway_mm BETWEEN 0 AND 150),
    bounce_mm INTEGER NOT NULL DEFAULT 0
        CHECK (bounce_mm BETWEEN 0 AND 100),
    measured_by_id INTEGER NOT NULL REFERENCES people(id),
    measured_at TEXT NOT NULL,
    approved_by_id INTEGER REFERENCES people(id),
    approved_at TEXT,
    withdrawn_at TEXT,
    withdraw_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (vehicle_id IS NULL)),
    CHECK (status = 'draft'
        OR (approved_by_id IS NOT NULL AND approved_at IS NOT NULL
            AND approved_at >= measured_at
            AND approved_by_id <> measured_by_id)
        OR status = 'withdrawn'),
    CHECK (status <> 'withdrawn'
        OR (withdrawn_at IS NOT NULL AND withdraw_reason <> ''))
);
CREATE TABLE gauging_profile_points (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES gauging_profiles(id),
    height_mm INTEGER NOT NULL CHECK (height_mm BETWEEN 0 AND 5000),
    half_width_mm INTEGER NOT NULL
        CHECK (half_width_mm BETWEEN 100 AND 2500),
    UNIQUE (profile_id, height_mm)
);
CREATE TABLE gauging_clearances (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('platform', 'bridge', 'tunnel', 'footbridge', 'signal',
         'lineside', 'other')),
    name TEXT NOT NULL,
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    structure_id INTEGER REFERENCES structures(id),
    milepost_m INTEGER NOT NULL CHECK (milepost_m >= 0),
    side TEXT NOT NULL CHECK (side IN ('left', 'right', 'both')),
    soffit_height_mm INTEGER
        CHECK (soffit_height_mm BETWEEN 2500 AND 8000),
    status TEXT NOT NULL DEFAULT 'current' CHECK (status IN
        ('current', 'superseded', 'invalidated')),
    surveyed_by_id INTEGER NOT NULL REFERENCES people(id),
    surveyed_at TEXT NOT NULL,
    resurvey_due_on TEXT NOT NULL,
    superseded_by_id INTEGER REFERENCES gauging_clearances(id),
    invalidated_at TEXT,
    invalidate_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((section_id IS NULL) <> (station_id IS NULL)),
    CHECK (kind NOT IN ('tunnel', 'bridge', 'footbridge')
        OR soffit_height_mm IS NOT NULL),
    CHECK (kind <> 'platform' OR side IN ('left', 'right')),
    CHECK (resurvey_due_on > substr(surveyed_at, 1, 10)),
    CHECK (status <> 'superseded' OR superseded_by_id IS NOT NULL),
    CHECK (status <> 'invalidated'
        OR (invalidated_at IS NOT NULL AND invalidate_reason <> ''))
);
CREATE TABLE gauging_clearance_points (
    id INTEGER PRIMARY KEY,
    clearance_id INTEGER NOT NULL REFERENCES gauging_clearances(id),
    height_mm INTEGER NOT NULL CHECK (height_mm BETWEEN 0 AND 6000),
    clearance_mm INTEGER NOT NULL
        CHECK (clearance_mm BETWEEN 500 AND 6000),
    UNIQUE (clearance_id, height_mm)
);
CREATE TABLE gauging_assessments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    profile_id INTEGER NOT NULL REFERENCES gauging_profiles(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    status TEXT NOT NULL DEFAULT 'current' CHECK (status IN
        ('current', 'superseded', 'stale')),
    verdict TEXT NOT NULL CHECK (verdict IN
        ('clear', 'restricted', 'foul', 'unknown')),
    worst_margin_mm INTEGER,
    worst_clearance_id INTEGER REFERENCES gauging_clearances(id),
    max_speed_kmh INTEGER CHECK (max_speed_kmh BETWEEN 5 AND 160),
    clearances_checked INTEGER NOT NULL DEFAULT 0
        CHECK (clearances_checked >= 0),
    stale_clearances INTEGER NOT NULL DEFAULT 0
        CHECK (stale_clearances >= 0),
    assessed_by_id INTEGER NOT NULL REFERENCES people(id),
    assessed_at TEXT NOT NULL,
    stale_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((verdict = 'unknown')
        = (worst_margin_mm IS NULL AND clearances_checked = 0)),
    CHECK ((verdict = 'foul') = (max_speed_kmh IS NULL
        AND verdict <> 'unknown')
        OR verdict = 'unknown'),
    CHECK (verdict <> 'foul' OR worst_margin_mm < 0),
    CHECK (verdict NOT IN ('clear', 'restricted')
        OR worst_margin_mm >= 0),
    CHECK (status <> 'stale' OR stale_reason <> '')
);
CREATE TABLE gauging_assessment_lines (
    id INTEGER PRIMARY KEY,
    assessment_id INTEGER NOT NULL REFERENCES gauging_assessments(id),
    clearance_id INTEGER NOT NULL REFERENCES gauging_clearances(id),
    verdict TEXT NOT NULL CHECK (verdict IN
        ('clear', 'restricted', 'foul')),
    worst_margin_mm INTEGER NOT NULL,
    at_height_mm INTEGER NOT NULL CHECK (at_height_mm BETWEEN 0 AND 6000),
    vertical_margin_mm INTEGER,
    UNIQUE (assessment_id, clearance_id)
);
CREATE TABLE gauging_runs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    profile_id INTEGER REFERENCES gauging_profiles(id),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'running', 'completed', 'aborted', 'cancelled')),
    planned_for TEXT NOT NULL,
    planned_at TEXT NOT NULL,
    planned_by_id INTEGER NOT NULL REFERENCES people(id),
    lead_id INTEGER NOT NULL REFERENCES people(id),
    frame_half_width_mm INTEGER NOT NULL
        CHECK (frame_half_width_mm BETWEEN 500 AND 2500),
    frame_height_mm INTEGER NOT NULL
        CHECK (frame_height_mm BETWEEN 2000 AND 6000),
    max_speed_kmh INTEGER NOT NULL CHECK (max_speed_kmh BETWEEN 5 AND 60),
    started_at TEXT,
    started_by_id INTEGER REFERENCES people(id),
    finished_at TEXT,
    finished_by_id INTEGER REFERENCES people(id),
    distance_m INTEGER CHECK (distance_m >= 0),
    abort_reason TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (vehicle_id IS NULL)),
    CHECK (planned_for >= substr(planned_at, 1, 10)),
    CHECK (status NOT IN ('running', 'completed', 'aborted')
        OR (started_at IS NOT NULL AND started_by_id IS NOT NULL)),
    CHECK (status NOT IN ('completed', 'aborted')
        OR (finished_at IS NOT NULL AND finished_by_id IS NOT NULL
            AND finished_at >= started_at)),
    CHECK (status <> 'completed' OR distance_m IS NOT NULL),
    CHECK (status <> 'aborted' OR abort_reason <> ''),
    CHECK (status <> 'cancelled'
        OR (cancel_reason <> '' AND started_at IS NULL))
);
CREATE TABLE gauging_run_stages (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES gauging_runs(id),
    at TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN
        ('planned', 'started', 'finding', 'finding_resolved', 'cost',
         'note', 'completed', 'aborted', 'cancelled')),
    summary TEXT NOT NULL,
    by_id INTEGER REFERENCES people(id),
    created_at TEXT NOT NULL
);
CREATE TABLE gauging_run_findings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    run_id INTEGER NOT NULL REFERENCES gauging_runs(id),
    clearance_id INTEGER REFERENCES gauging_clearances(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('contact', 'near_miss', 'vegetation', 'debris', 'other')),
    severity TEXT NOT NULL CHECK (severity IN
        ('minor', 'major', 'critical')),
    margin_mm INTEGER CHECK (margin_mm BETWEEN -2000 AND 5000),
    description TEXT NOT NULL,
    found_at TEXT NOT NULL,
    found_by_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN
        ('open', 'resolved')),
    resolved_at TEXT,
    resolved_by_id INTEGER REFERENCES people(id),
    resolution TEXT NOT NULL DEFAULT '',
    defect_id INTEGER REFERENCES defects(id),
    created_at TEXT NOT NULL,
    CHECK (kind <> 'contact'
        OR (margin_mm IS NOT NULL AND margin_mm <= 0
            AND severity = 'critical')),
    CHECK (margin_mm IS NULL OR margin_mm >= 0
        OR severity = 'critical'),
    CHECK (status <> 'resolved'
        OR (resolved_at IS NOT NULL AND resolved_by_id IS NOT NULL
            AND resolution <> '' AND resolved_at >= found_at)),
    CHECK (status = 'resolved' OR resolved_at IS NULL)
);
CREATE TABLE gauging_run_costs (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL REFERENCES gauging_runs(id),
    kind TEXT NOT NULL CHECK (kind IN ('labour', 'equipment', 'other')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    labour_minutes INTEGER CHECK (labour_minutes > 0),
    rate_cents_per_hour INTEGER CHECK (rate_cents_per_hour >= 0),
    equipment_days INTEGER CHECK (equipment_days > 0),
    price_cents_per_day INTEGER CHECK (price_cents_per_day >= 0),
    incurred_on TEXT NOT NULL,
    reference TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'labour')
        = (labour_minutes IS NOT NULL
            AND rate_cents_per_hour IS NOT NULL)),
    CHECK (kind = 'labour'
        OR (labour_minutes IS NULL AND rate_cents_per_hour IS NULL)),
    CHECK ((kind = 'equipment')
        = (equipment_days IS NOT NULL
            AND price_cents_per_day IS NOT NULL)),
    CHECK (kind = 'equipment'
        OR (equipment_days IS NULL AND price_cents_per_day IS NULL))
);
CREATE TABLE gauging_restrictions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    kind TEXT NOT NULL CHECK (kind IN ('speed', 'prohibition')),
    max_speed_kmh INTEGER CHECK (max_speed_kmh BETWEEN 5 AND 160),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN
        ('active', 'lifted')),
    imposed_by_id INTEGER NOT NULL REFERENCES people(id),
    imposed_at TEXT NOT NULL,
    expires_on TEXT,
    lifted_by_id INTEGER REFERENCES people(id),
    lifted_at TEXT,
    lift_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((locomotive_id IS NULL) <> (vehicle_id IS NULL)),
    CHECK ((kind = 'speed') = (max_speed_kmh IS NOT NULL)),
    CHECK (expires_on IS NULL
        OR expires_on > substr(imposed_at, 1, 10)),
    CHECK (status <> 'lifted'
        OR (lifted_by_id IS NOT NULL AND lifted_at IS NOT NULL
            AND lift_reason <> '' AND lifted_at >= imposed_at)),
    CHECK (status = 'lifted' OR lifted_at IS NULL)
);
CREATE UNIQUE INDEX idx_gauging_profiles_active_loco
    ON gauging_profiles(locomotive_id) WHERE status = 'active';
CREATE UNIQUE INDEX idx_gauging_profiles_active_vehicle
    ON gauging_profiles(vehicle_id) WHERE status = 'active';
CREATE INDEX idx_gauging_profiles_asset
    ON gauging_profiles(locomotive_id, vehicle_id, status);
CREATE INDEX idx_gauging_profile_points_profile
    ON gauging_profile_points(profile_id, height_mm);
CREATE INDEX idx_gauging_clearances_section
    ON gauging_clearances(section_id, status);
CREATE INDEX idx_gauging_clearances_station
    ON gauging_clearances(station_id, status);
CREATE INDEX idx_gauging_clearances_due
    ON gauging_clearances(status, resurvey_due_on);
CREATE INDEX idx_gauging_clearance_points_clearance
    ON gauging_clearance_points(clearance_id, height_mm);
CREATE UNIQUE INDEX idx_gauging_assessments_current
    ON gauging_assessments(profile_id, section_id)
    WHERE status = 'current';
CREATE INDEX idx_gauging_assessments_section
    ON gauging_assessments(section_id, status);
CREATE INDEX idx_gauging_assessment_lines_assessment
    ON gauging_assessment_lines(assessment_id, worst_margin_mm);
CREATE UNIQUE INDEX idx_gauging_runs_live_section
    ON gauging_runs(section_id)
    WHERE status IN ('planned', 'running');
CREATE INDEX idx_gauging_runs_status
    ON gauging_runs(status, planned_for);
CREATE INDEX idx_gauging_run_stages_run
    ON gauging_run_stages(run_id, at);
CREATE INDEX idx_gauging_run_findings_run
    ON gauging_run_findings(run_id, status);
CREATE INDEX idx_gauging_run_costs_run ON gauging_run_costs(run_id, kind);
CREATE INDEX idx_gauging_restrictions_asset
    ON gauging_restrictions(locomotive_id, vehicle_id, section_id, status);
"""

_MIGRATION_101 = """
-- On-train data/event recorders: units fitted to locomotives, the
-- downloads taken off them, the events extracted from those
-- downloads, and the calibration exams that make the evidence worth
-- relying on.  A download period may not overlap an earlier period
-- for the same unit and the same SHA-256 is never filed twice, so
-- one unit tells one story per minute; the coverage gap between
-- successive periods is stored, derived at download time.  Event
-- severity is floored by kind and measured magnitude in the domain
-- module (overspeed excess against the section limit snapshotted
-- here, deceleration, overrun distance, gap length); critical
-- events raise incidents, and events link to incidents/defects.
-- Calibration verdicts are derived from the measured speed error;
-- a download snapshots the calibration due date so a period running
-- past it stays flagged however the unit is later recalibrated.
-- Moments are ISO text 'YYYY-MM-DDTHH:MM'; speeds are integer
-- tenths of a km/h, deceleration integer tenths of a m/s^2, memory
-- whole megabytes of 1,000,000 bytes, money integer cents.
CREATE TABLE recorder_units (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    serial TEXT NOT NULL UNIQUE,
    recorder_type TEXT NOT NULL CHECK (recorder_type IN
        ('otmr', 'event_recorder', 'speed_recorder', 'combined')),
    manufacturer TEXT NOT NULL DEFAULT '',
    model TEXT NOT NULL DEFAULT '',
    firmware TEXT NOT NULL DEFAULT '',
    channels INTEGER NOT NULL CHECK (channels BETWEEN 1 AND 64),
    memory_capacity_mb INTEGER NOT NULL
        CHECK (memory_capacity_mb BETWEEN 1 AND 65536),
    download_interval_days INTEGER NOT NULL
        CHECK (download_interval_days BETWEEN 1 AND 365),
    status TEXT NOT NULL DEFAULT 'spare' CHECK (status IN
        ('spare', 'fitted', 'faulty', 'quarantined', 'withdrawn')),
    locomotive_id INTEGER REFERENCES locomotives(id),
    fitted_at TEXT,
    fitted_by_id INTEGER REFERENCES people(id),
    removed_at TEXT,
    removed_by_id INTEGER REFERENCES people(id),
    remove_reason TEXT NOT NULL DEFAULT '',
    fault_description TEXT NOT NULL DEFAULT '',
    quarantine_reason TEXT NOT NULL DEFAULT '',
    quarantined_at TEXT,
    calibration_due_on TEXT NOT NULL,
    acquired_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'fitted'
        OR (locomotive_id IS NOT NULL AND fitted_at IS NOT NULL
            AND fitted_by_id IS NOT NULL)),
    CHECK (status NOT IN ('spare', 'withdrawn')
        OR (locomotive_id IS NULL AND fitted_at IS NULL)),
    CHECK (status <> 'faulty' OR fault_description <> ''),
    CHECK (status <> 'quarantined'
        OR (quarantine_reason <> '' AND quarantined_at IS NOT NULL)),
    CHECK (removed_at IS NULL OR removed_by_id IS NOT NULL)
);
CREATE TABLE recorder_downloads (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    unit_id INTEGER NOT NULL REFERENCES recorder_units(id),
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    status TEXT NOT NULL DEFAULT 'received' CHECK (status IN
        ('received', 'analysed', 'quarantined', 'archived')),
    downloaded_at TEXT NOT NULL,
    downloaded_by_id INTEGER NOT NULL REFERENCES people(id),
    period_start TEXT NOT NULL,
    period_end TEXT NOT NULL,
    file_name TEXT NOT NULL,
    checksum_sha256 TEXT NOT NULL UNIQUE
        CHECK (length(checksum_sha256) = 64),
    size_bytes INTEGER NOT NULL CHECK (size_bytes > 0),
    gap_count INTEGER NOT NULL DEFAULT 0 CHECK (gap_count >= 0),
    gap_minutes INTEGER NOT NULL DEFAULT 0 CHECK (gap_minutes >= 0),
    coverage_gap_minutes INTEGER NOT NULL DEFAULT 0
        CHECK (coverage_gap_minutes >= 0),
    calibration_due_on TEXT NOT NULL,
    calibration_in_date INTEGER NOT NULL
        CHECK (calibration_in_date IN (0, 1)),
    verified_at TEXT,
    verified_by_id INTEGER REFERENCES people(id),
    analysed_at TEXT,
    analysed_by_id INTEGER REFERENCES people(id),
    retention_until TEXT NOT NULL,
    archived_at TEXT,
    archived_by_id INTEGER REFERENCES people(id),
    archive_ref TEXT NOT NULL DEFAULT '',
    quarantine_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (period_end > period_start),
    CHECK (period_end <= downloaded_at),
    CHECK ((gap_count = 0) = (gap_minutes = 0)),
    CHECK (calibration_in_date
        = (substr(period_end, 1, 10) <= calibration_due_on)),
    CHECK (verified_at IS NULL
        OR (verified_by_id IS NOT NULL
            AND verified_at >= downloaded_at)),
    CHECK (status NOT IN ('analysed', 'archived')
        OR (analysed_at IS NOT NULL AND analysed_by_id IS NOT NULL
            AND verified_at IS NOT NULL)),
    CHECK (status <> 'archived'
        OR (archived_at IS NOT NULL AND archived_by_id IS NOT NULL
            AND archive_ref <> ''
            AND archived_at >= analysed_at)),
    CHECK (status <> 'quarantined' OR quarantine_reason <> '')
);
CREATE TABLE recorder_events (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    download_id INTEGER NOT NULL REFERENCES recorder_downloads(id),
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('overspeed', 'harsh_braking', 'aws_intervention',
         'tpws_intervention', 'station_overrun',
         'signal_passed_at_danger', 'data_gap')),
    severity TEXT NOT NULL CHECK (severity IN
        ('minor', 'major', 'critical')),
    status TEXT NOT NULL DEFAULT 'unreviewed' CHECK (status IN
        ('unreviewed', 'reviewed', 'actioned', 'closed')),
    occurred_at TEXT NOT NULL,
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    service_id INTEGER REFERENCES services(id),
    driver_id INTEGER REFERENCES people(id),
    speed_tenths_kmh INTEGER
        CHECK (speed_tenths_kmh BETWEEN 0 AND 2000),
    limit_tenths_kmh INTEGER
        CHECK (limit_tenths_kmh BETWEEN 10 AND 2000),
    excess_tenths_kmh INTEGER,
    deceleration_tenths INTEGER
        CHECK (deceleration_tenths BETWEEN 1 AND 50),
    overrun_m INTEGER CHECK (overrun_m BETWEEN 1 AND 10000),
    gap_minutes INTEGER CHECK (gap_minutes > 0),
    description TEXT NOT NULL,
    extracted_by_id INTEGER NOT NULL REFERENCES people(id),
    reviewed_at TEXT,
    reviewed_by_id INTEGER REFERENCES people(id),
    review_notes TEXT NOT NULL DEFAULT '',
    action_text TEXT NOT NULL DEFAULT '',
    action_owner_id INTEGER REFERENCES people(id),
    action_due_on TEXT,
    actioned_at TEXT,
    closed_at TEXT,
    closed_by_id INTEGER REFERENCES people(id),
    closure TEXT NOT NULL DEFAULT '',
    incident_id INTEGER REFERENCES incidents(id),
    defect_id INTEGER REFERENCES defects(id),
    created_at TEXT NOT NULL,
    CHECK (kind <> 'overspeed'
        OR (section_id IS NOT NULL
            AND speed_tenths_kmh IS NOT NULL
            AND limit_tenths_kmh IS NOT NULL
            AND excess_tenths_kmh > 0)),
    CHECK (kind <> 'harsh_braking'
        OR deceleration_tenths IS NOT NULL),
    CHECK (kind = 'harsh_braking' OR deceleration_tenths IS NULL),
    CHECK (kind <> 'station_overrun'
        OR (station_id IS NOT NULL AND overrun_m IS NOT NULL)),
    CHECK (kind = 'station_overrun' OR overrun_m IS NULL),
    CHECK (kind <> 'data_gap'
        OR (gap_minutes IS NOT NULL AND speed_tenths_kmh IS NULL)),
    CHECK (kind = 'data_gap' OR gap_minutes IS NULL),
    CHECK (kind <> 'signal_passed_at_danger'
        OR section_id IS NOT NULL OR station_id IS NOT NULL),
    CHECK (excess_tenths_kmh IS NULL
        OR (speed_tenths_kmh IS NOT NULL
            AND limit_tenths_kmh IS NOT NULL
            AND excess_tenths_kmh
                = speed_tenths_kmh - limit_tenths_kmh)),
    CHECK (status = 'unreviewed'
        OR (reviewed_at IS NOT NULL AND reviewed_by_id IS NOT NULL
            AND review_notes <> ''
            AND reviewed_at >= occurred_at)),
    CHECK (status NOT IN ('actioned', 'closed')
        OR action_text = '' OR action_owner_id IS NOT NULL),
    CHECK (status <> 'actioned'
        OR (action_text <> '' AND action_owner_id IS NOT NULL
            AND action_due_on IS NOT NULL
            AND actioned_at IS NOT NULL)),
    CHECK (status <> 'closed'
        OR (closed_at IS NOT NULL AND closed_by_id IS NOT NULL
            AND closure <> '' AND closed_at >= reviewed_at))
);
CREATE TABLE recorder_calibrations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    unit_id INTEGER NOT NULL REFERENCES recorder_units(id),
    examined_at TEXT NOT NULL,
    examined_by_id INTEGER NOT NULL REFERENCES people(id),
    reference_speed_tenths_kmh INTEGER NOT NULL
        CHECK (reference_speed_tenths_kmh BETWEEN 10 AND 2000),
    measured_error_tenths_kmh INTEGER NOT NULL
        CHECK (measured_error_tenths_kmh BETWEEN -1000 AND 1000),
    claimed_result TEXT NOT NULL CHECK (claimed_result IN
        ('pass', 'fail')),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    next_due_on TEXT,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((result = 'pass') = (next_due_on IS NOT NULL)),
    CHECK (result <> 'pass'
        OR (claimed_result = 'pass'
            AND measured_error_tenths_kmh BETWEEN -5 AND 5)),
    CHECK (next_due_on IS NULL
        OR next_due_on > substr(examined_at, 1, 10))
);
CREATE TABLE recorder_log (
    id INTEGER PRIMARY KEY,
    unit_id INTEGER NOT NULL REFERENCES recorder_units(id),
    at TEXT NOT NULL,
    stage TEXT NOT NULL CHECK (stage IN
        ('registered', 'fitted', 'removed', 'faulty', 'quarantined',
         'withdrawn', 'calibrated', 'downloaded', 'verified',
         'analysed', 'archived', 'event', 'event_reviewed',
         'event_escalated', 'event_actioned', 'event_closed',
         'event_linked', 'note')),
    summary TEXT NOT NULL,
    by_id INTEGER REFERENCES people(id),
    created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX idx_recorder_units_attached_loco
    ON recorder_units(locomotive_id)
    WHERE locomotive_id IS NOT NULL
        AND status IN ('fitted', 'faulty', 'quarantined');
CREATE INDEX idx_recorder_units_status
    ON recorder_units(status, calibration_due_on);
CREATE INDEX idx_recorder_downloads_unit
    ON recorder_downloads(unit_id, period_start);
CREATE INDEX idx_recorder_downloads_loco
    ON recorder_downloads(locomotive_id, downloaded_at);
CREATE INDEX idx_recorder_downloads_status
    ON recorder_downloads(status, retention_until);
CREATE INDEX idx_recorder_events_download
    ON recorder_events(download_id, occurred_at);
CREATE INDEX idx_recorder_events_status
    ON recorder_events(status, severity, occurred_at);
CREATE INDEX idx_recorder_events_loco
    ON recorder_events(locomotive_id, kind, occurred_at);
CREATE INDEX idx_recorder_events_driver
    ON recorder_events(driver_id, kind);
CREATE INDEX idx_recorder_calibrations_unit
    ON recorder_calibrations(unit_id, examined_at);
CREATE INDEX idx_recorder_log_unit ON recorder_log(unit_id, at);
"""

_MIGRATION_102 = """
-- Detonators (fog signals): the explosives book.  Batches are
-- received into a named store at a station and every quantity
-- change after that is a row in detonator_movements, so the stock
-- in a store, out on issue, in quarantine, exploded, disposed of
-- or lost is always SUM() over the ledger and never a counter that
-- can drift from it.  A movement carries one signed delta per
-- bucket (store, issued, quarantine, consumed, disposed, lost);
-- the deltas sum to zero except a receipt, which brings stock
-- into the book, a stocktake adjustment, which is exactly the
-- discrepancy the count found, and a transfer, which is a
-- matched out/in pair between two stores.  Issues go to a named person, a
-- signal box or a locomotive under a competent custodian; use on
-- the rail is placed, exploded, removed unused or misfired, and a
-- misfire waits its half hour before recovery into quarantine.
-- Expired or damaged stock is quarantined and disposed of only
-- under an authorised person with a witness.  Moments are ISO
-- text 'YYYY-MM-DDTHH:MM' so waiting periods compare
-- lexicographically; quantities are whole detonators and money is
-- integer cents.
CREATE TABLE detonator_stores (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    location TEXT NOT NULL,
    keeper_id INTEGER NOT NULL REFERENCES people(id),
    min_stock INTEGER NOT NULL DEFAULT 24
        CHECK (min_stock BETWEEN 0 AND 10000),
    capacity INTEGER NOT NULL DEFAULT 500
        CHECK (capacity BETWEEN 1 AND 100000),
    inspection_interval_days INTEGER NOT NULL DEFAULT 30
        CHECK (inspection_interval_days BETWEEN 1 AND 366),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'closed')),
    closed_at TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (min_stock <= capacity),
    CHECK ((status = 'closed') = (closed_at IS NOT NULL)),
    CHECK (status <> 'closed' OR close_reason <> '')
);
CREATE TABLE detonator_batches (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    store_id INTEGER NOT NULL REFERENCES detonator_stores(id),
    supplier TEXT NOT NULL,
    supplier_batch TEXT NOT NULL,
    quantity_received INTEGER NOT NULL
        CHECK (quantity_received BETWEEN 1 AND 10000),
    unit_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (unit_cost_cents >= 0),
    manufactured_on TEXT NOT NULL,
    expires_on TEXT NOT NULL,
    received_at TEXT NOT NULL,
    received_by_id INTEGER NOT NULL REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (supplier, supplier_batch),
    CHECK (expires_on > manufactured_on),
    CHECK (manufactured_on <= substr(received_at, 1, 10)),
    CHECK (expires_on >= substr(received_at, 1, 10))
);
CREATE TABLE detonator_issues (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    batch_id INTEGER NOT NULL REFERENCES detonator_batches(id),
    store_id INTEGER NOT NULL REFERENCES detonator_stores(id),
    holder_kind TEXT NOT NULL
        CHECK (holder_kind IN ('person', 'signal_box', 'locomotive')),
    person_id INTEGER REFERENCES people(id),
    signal_asset_id INTEGER REFERENCES signal_assets(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    custodian_id INTEGER NOT NULL REFERENCES people(id),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 500),
    purpose TEXT NOT NULL CHECK (purpose IN
        ('fog_working', 'protection', 'standing_stock', 'training')),
    issued_at TEXT NOT NULL,
    issued_by_id INTEGER NOT NULL REFERENCES people(id),
    due_back_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'closed')),
    closed_at TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((holder_kind = 'person') = (person_id IS NOT NULL)),
    CHECK ((holder_kind = 'signal_box')
        = (signal_asset_id IS NOT NULL)),
    CHECK ((holder_kind = 'locomotive')
        = (locomotive_id IS NOT NULL)),
    CHECK (holder_kind <> 'person' OR custodian_id = person_id),
    CHECK (due_back_on >= substr(issued_at, 1, 10)),
    CHECK ((status = 'closed') = (closed_at IS NOT NULL)),
    CHECK (closed_at IS NULL OR closed_at >= issued_at)
);
CREATE TABLE detonator_uses (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    issue_id INTEGER NOT NULL REFERENCES detonator_issues(id),
    purpose TEXT NOT NULL CHECK (purpose IN
        ('fog_working', 'protection', 'testing')),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 500),
    exploded_quantity INTEGER NOT NULL DEFAULT 0
        CHECK (exploded_quantity >= 0),
    misfired_quantity INTEGER NOT NULL DEFAULT 0
        CHECK (misfired_quantity >= 0),
    recovered_quantity INTEGER NOT NULL DEFAULT 0
        CHECK (recovered_quantity >= 0),
    removed_quantity INTEGER NOT NULL DEFAULT 0
        CHECK (removed_quantity >= 0),
    status TEXT NOT NULL DEFAULT 'placed' CHECK (status IN
        ('placed', 'partially_exploded', 'exploded', 'misfired',
         'recovered', 'removed', 'closed')),
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    milepost_m INTEGER CHECK (milepost_m >= 0),
    weather_observation_id INTEGER
        REFERENCES weather_observations(id),
    placed_at TEXT NOT NULL,
    placed_by_id INTEGER NOT NULL REFERENCES people(id),
    outcome_at TEXT,
    outcome_by_id INTEGER REFERENCES people(id),
    misfired_at TEXT,
    incident_id INTEGER REFERENCES incidents(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((station_id IS NULL) <> (section_id IS NULL)),
    CHECK (purpose <> 'fog_working'
        OR weather_observation_id IS NOT NULL),
    CHECK (exploded_quantity + misfired_quantity
        + removed_quantity <= quantity),
    CHECK (recovered_quantity <= misfired_quantity),
    CHECK (status <> 'exploded' OR exploded_quantity = quantity),
    CHECK (status <> 'removed' OR removed_quantity = quantity),
    CHECK (status <> 'misfired'
        OR (misfired_at IS NOT NULL
            AND recovered_quantity < misfired_quantity)),
    CHECK (status <> 'recovered'
        OR (misfired_quantity > 0
            AND recovered_quantity = misfired_quantity)),
    CHECK (misfired_at IS NULL OR misfired_at >= placed_at),
    CHECK (outcome_at IS NULL OR outcome_at >= placed_at)
);
CREATE TABLE detonator_quarantines (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    batch_id INTEGER NOT NULL REFERENCES detonator_batches(id),
    store_id INTEGER NOT NULL REFERENCES detonator_stores(id),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    reason TEXT NOT NULL CHECK (reason IN
        ('expired', 'damaged', 'water_damaged', 'suspect', 'misfire')),
    quarantined_at TEXT NOT NULL,
    quarantined_by_id INTEGER NOT NULL REFERENCES people(id),
    issue_id INTEGER REFERENCES detonator_issues(id),
    use_id INTEGER REFERENCES detonator_uses(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (reason <> 'misfire' OR use_id IS NOT NULL)
);
CREATE TABLE detonator_disposals (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    quarantine_id INTEGER NOT NULL
        REFERENCES detonator_quarantines(id),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    method TEXT NOT NULL CHECK (method IN
        ('return_to_supplier', 'contractor_detonation',
         'police_collection', 'soaking')),
    authorised_by_id INTEGER NOT NULL REFERENCES people(id),
    witness_id INTEGER NOT NULL REFERENCES people(id),
    planned_for TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'completed', 'cancelled')),
    completed_at TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    certificate_ref TEXT NOT NULL DEFAULT '',
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (authorised_by_id <> witness_id),
    CHECK ((status = 'completed') = (completed_at IS NOT NULL)),
    CHECK (status <> 'completed'
        OR (completed_by_id IS NOT NULL AND certificate_ref <> ''
            AND substr(completed_at, 1, 10) >= planned_for)),
    CHECK (status <> 'cancelled' OR cancel_reason <> '')
);
CREATE TABLE detonator_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    store_id INTEGER NOT NULL REFERENCES detonator_stores(id),
    kind TEXT NOT NULL CHECK (kind IN ('inspection', 'stocktake')),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    second_checker_id INTEGER REFERENCES people(id),
    inspected_at TEXT NOT NULL,
    security_ok INTEGER CHECK (security_ok IN (0, 1)),
    signage_ok INTEGER CHECK (signage_ok IN (0, 1)),
    segregation_ok INTEGER CHECK (segregation_ok IN (0, 1)),
    dry_ok INTEGER CHECK (dry_ok IN (0, 1)),
    expected_quantity INTEGER CHECK (expected_quantity >= 0),
    counted_quantity INTEGER CHECK (counted_quantity >= 0),
    discrepancy INTEGER,
    result TEXT NOT NULL
        CHECK (result IN ('pass', 'fail', 'discrepancy')),
    status TEXT NOT NULL DEFAULT 'closed'
        CHECK (status IN ('open', 'closed', 'resolved')),
    findings TEXT NOT NULL DEFAULT '',
    resolved_at TEXT,
    resolved_by_id INTEGER REFERENCES people(id),
    resolution TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'inspection')
        = (security_ok IS NOT NULL AND signage_ok IS NOT NULL
           AND segregation_ok IS NOT NULL AND dry_ok IS NOT NULL)),
    CHECK ((kind = 'stocktake')
        = (second_checker_id IS NOT NULL
           AND expected_quantity IS NOT NULL
           AND counted_quantity IS NOT NULL
           AND discrepancy IS NOT NULL)),
    CHECK (kind <> 'stocktake'
        OR discrepancy = counted_quantity - expected_quantity),
    CHECK (second_checker_id IS NULL
        OR second_checker_id <> inspector_id),
    CHECK (result <> 'discrepancy' OR kind = 'stocktake'),
    CHECK ((status = 'resolved')
        = (resolved_at IS NOT NULL AND resolved_by_id IS NOT NULL
           AND resolution <> '')),
    CHECK (resolved_at IS NULL OR resolved_at >= inspected_at)
);
CREATE TABLE detonator_stocktake_lines (
    id INTEGER PRIMARY KEY,
    inspection_id INTEGER NOT NULL
        REFERENCES detonator_inspections(id),
    batch_id INTEGER NOT NULL REFERENCES detonator_batches(id),
    expected_quantity INTEGER NOT NULL
        CHECK (expected_quantity >= 0),
    counted_quantity INTEGER NOT NULL
        CHECK (counted_quantity >= 0),
    discrepancy INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE (inspection_id, batch_id),
    CHECK (discrepancy = counted_quantity - expected_quantity)
);
CREATE TABLE detonator_movements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    batch_id INTEGER NOT NULL REFERENCES detonator_batches(id),
    store_id INTEGER REFERENCES detonator_stores(id),
    other_store_id INTEGER REFERENCES detonator_stores(id),
    issue_id INTEGER REFERENCES detonator_issues(id),
    use_id INTEGER REFERENCES detonator_uses(id),
    quarantine_id INTEGER REFERENCES detonator_quarantines(id),
    disposal_id INTEGER REFERENCES detonator_disposals(id),
    inspection_id INTEGER REFERENCES detonator_inspections(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('receipt', 'issue', 'return', 'return_quarantine',
         'exploded', 'misfire_recovered', 'lost', 'quarantine',
         'release', 'disposal', 'transfer_out', 'transfer_in',
         'stocktake_adjustment')),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 10000),
    store_delta INTEGER NOT NULL DEFAULT 0,
    issued_delta INTEGER NOT NULL DEFAULT 0,
    quarantine_delta INTEGER NOT NULL DEFAULT 0,
    consumed_delta INTEGER NOT NULL DEFAULT 0,
    disposed_delta INTEGER NOT NULL DEFAULT 0,
    lost_delta INTEGER NOT NULL DEFAULT 0,
    at TEXT NOT NULL,
    by_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (store_delta BETWEEN -quantity AND quantity),
    CHECK (issued_delta BETWEEN -quantity AND quantity),
    CHECK (quarantine_delta BETWEEN -quantity AND quantity),
    CHECK (consumed_delta BETWEEN -quantity AND quantity),
    CHECK (disposed_delta BETWEEN -quantity AND quantity),
    CHECK (lost_delta BETWEEN -quantity AND quantity),
    CHECK (kind NOT IN ('receipt', 'stocktake_adjustment',
            'transfer_out', 'transfer_in')
        OR store_delta + issued_delta + quarantine_delta
           + consumed_delta + disposed_delta + lost_delta
           = store_delta),
    CHECK (kind IN ('receipt', 'stocktake_adjustment',
            'transfer_out', 'transfer_in')
        OR store_delta + issued_delta + quarantine_delta
           + consumed_delta + disposed_delta + lost_delta = 0),
    CHECK (kind <> 'receipt'
        OR (store_delta = quantity AND store_id IS NOT NULL)),
    CHECK (kind <> 'issue'
        OR (store_delta = -quantity AND issued_delta = quantity
            AND issue_id IS NOT NULL)),
    CHECK (kind <> 'return'
        OR (issued_delta = -quantity AND store_delta = quantity
            AND issue_id IS NOT NULL)),
    CHECK (kind <> 'return_quarantine'
        OR (issued_delta = -quantity
            AND quarantine_delta = quantity
            AND quarantine_id IS NOT NULL)),
    CHECK (kind <> 'exploded'
        OR (issued_delta = -quantity AND consumed_delta = quantity
            AND use_id IS NOT NULL)),
    CHECK (kind <> 'misfire_recovered'
        OR (issued_delta = -quantity
            AND quarantine_delta = quantity
            AND use_id IS NOT NULL AND quarantine_id IS NOT NULL)),
    CHECK (kind <> 'lost'
        OR (issued_delta = -quantity AND lost_delta = quantity
            AND issue_id IS NOT NULL)),
    CHECK (kind <> 'quarantine'
        OR (store_delta = -quantity
            AND quarantine_delta = quantity
            AND quarantine_id IS NOT NULL)),
    CHECK (kind <> 'release'
        OR (quarantine_delta = -quantity AND store_delta = quantity
            AND quarantine_id IS NOT NULL)),
    CHECK (kind <> 'disposal'
        OR (quarantine_delta = -quantity
            AND disposed_delta = quantity
            AND disposal_id IS NOT NULL)),
    CHECK (kind <> 'transfer_out'
        OR (store_delta = -quantity AND other_store_id IS NOT NULL)),
    CHECK (kind <> 'transfer_in'
        OR (store_delta = quantity AND other_store_id IS NOT NULL)),
    CHECK (kind <> 'stocktake_adjustment'
        OR (inspection_id IS NOT NULL
            AND store_delta IN (quantity, -quantity)))
);
CREATE INDEX idx_detonator_stores_station
    ON detonator_stores(station_id, status);
CREATE INDEX idx_detonator_batches_store
    ON detonator_batches(store_id, expires_on);
CREATE INDEX idx_detonator_batches_expiry
    ON detonator_batches(expires_on);
CREATE INDEX idx_detonator_issues_batch
    ON detonator_issues(batch_id, status);
CREATE INDEX idx_detonator_issues_store
    ON detonator_issues(store_id, status, due_back_on);
CREATE INDEX idx_detonator_issues_custodian
    ON detonator_issues(custodian_id, status);
CREATE INDEX idx_detonator_uses_issue
    ON detonator_uses(issue_id, status);
CREATE INDEX idx_detonator_quarantines_batch
    ON detonator_quarantines(batch_id, quarantined_at);
CREATE INDEX idx_detonator_disposals_quarantine
    ON detonator_disposals(quarantine_id, status);
CREATE INDEX idx_detonator_inspections_store
    ON detonator_inspections(store_id, kind, inspected_at);
CREATE INDEX idx_detonator_stocktake_lines_inspection
    ON detonator_stocktake_lines(inspection_id);
CREATE INDEX idx_detonator_movements_batch
    ON detonator_movements(batch_id, at, id);
CREATE INDEX idx_detonator_movements_store
    ON detonator_movements(store_id, kind, at);
CREATE INDEX idx_detonator_movements_issue
    ON detonator_movements(issue_id, at, id);
CREATE INDEX idx_detonator_movements_quarantine
    ON detonator_movements(quarantine_id, at, id);
"""

_MIGRATION_103 = """
-- Ballast and sleeper renewal: the permanent-way materials book.
-- Stone comes from an approved quarry source (gradation spec and an
-- approval that expires), arrives over a weighbridge, and is either
-- accepted into a named stockpile at a station or rejected for
-- contamination.  Every kilogram after that is a row in
-- ballast_movements carrying one signed delta per bucket (pile,
-- out to a job, placed in the track, wasted, condemned), so a
-- pile balance, a job's outstanding issue and the tonnage placed
-- are always SUM() over the ledger and never a counter that can
-- drift.  Sleepers keep the same discipline in their own ledger
-- (in store, out to a job, installed, scrapped) because they are
-- counted, not weighed.  A renewal job owns a possession window
-- on one section and a chainage within it; it cannot complete
-- until the after-profile is inside tolerance, the tamping is
-- done, issued material is placed or returned, and the fouled
-- spoil excavated has left under waste transfer notes.  Moments
-- are ISO text 'YYYY-MM-DDTHH:MM' so windows compare
-- lexicographically; ballast quantities are whole kilograms,
-- sleeper quantities whole sleepers, depths whole millimetres and
-- money integer cents.
CREATE TABLE ballast_sources (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    supplier TEXT NOT NULL,
    location TEXT NOT NULL,
    material TEXT NOT NULL CHECK (material IN
        ('granite', 'limestone', 'basalt', 'gravel', 'slag')),
    gradation_min_mm INTEGER NOT NULL
        CHECK (gradation_min_mm BETWEEN 5 AND 60),
    gradation_max_mm INTEGER NOT NULL
        CHECK (gradation_max_mm BETWEEN 10 AND 90),
    max_fines_permille INTEGER NOT NULL
        CHECK (max_fines_permille BETWEEN 0 AND 200),
    price_per_tonne_cents INTEGER NOT NULL DEFAULT 0
        CHECK (price_per_tonne_cents >= 0),
    haul_distance_m INTEGER NOT NULL DEFAULT 0
        CHECK (haul_distance_m >= 0),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'approved', 'suspended')),
    approved_on TEXT,
    approval_expires_on TEXT,
    approved_by_id INTEGER REFERENCES people(id),
    suspended_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (gradation_max_mm > gradation_min_mm),
    CHECK ((status = 'pending')
        = (approved_on IS NULL AND approval_expires_on IS NULL
           AND approved_by_id IS NULL)),
    CHECK (status = 'pending'
        OR approval_expires_on > approved_on),
    CHECK (status <> 'suspended' OR suspended_reason <> '')
);
CREATE TABLE ballast_stockpiles (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    location TEXT NOT NULL,
    material TEXT NOT NULL CHECK (material IN
        ('granite', 'limestone', 'basalt', 'gravel', 'slag')),
    capacity_kg INTEGER NOT NULL
        CHECK (capacity_kg BETWEEN 1000 AND 100000000),
    min_stock_kg INTEGER NOT NULL DEFAULT 0
        CHECK (min_stock_kg >= 0),
    keeper_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'closed')),
    closed_at TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (min_stock_kg <= capacity_kg),
    CHECK ((status = 'closed') = (closed_at IS NOT NULL)),
    CHECK (status <> 'closed' OR close_reason <> '')
);
CREATE TABLE ballast_deliveries (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    source_id INTEGER NOT NULL REFERENCES ballast_sources(id),
    stockpile_id INTEGER NOT NULL
        REFERENCES ballast_stockpiles(id),
    weighbridge_ticket TEXT NOT NULL UNIQUE,
    vehicle_reg TEXT NOT NULL,
    gross_kg INTEGER NOT NULL CHECK (gross_kg BETWEEN 1 AND 60000),
    tare_kg INTEGER NOT NULL CHECK (tare_kg BETWEEN 1 AND 40000),
    net_kg INTEGER NOT NULL CHECK (net_kg BETWEEN 1 AND 45000),
    contamination_permille INTEGER NOT NULL DEFAULT 0
        CHECK (contamination_permille BETWEEN 0 AND 1000),
    delivered_at TEXT NOT NULL,
    received_by_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'accepted', 'rejected')),
    decided_at TEXT,
    decided_by_id INTEGER REFERENCES people(id),
    decision_reason TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (gross_kg > tare_kg),
    CHECK (net_kg = gross_kg - tare_kg),
    CHECK ((status = 'pending')
        = (decided_at IS NULL AND decided_by_id IS NULL)),
    CHECK (status <> 'rejected' OR decision_reason <> ''),
    CHECK (status = 'accepted' OR cost_cents = 0),
    CHECK (decided_at IS NULL OR decided_at >= delivered_at)
);
CREATE TABLE ballast_sleeper_batches (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    supplier TEXT NOT NULL,
    supplier_batch TEXT NOT NULL,
    material TEXT NOT NULL
        CHECK (material IN ('timber', 'concrete', 'steel')),
    treatment TEXT NOT NULL CHECK (treatment IN
        ('creosote', 'cca', 'untreated', 'none', 'galvanised',
         'painted')),
    length_mm INTEGER NOT NULL
        CHECK (length_mm BETWEEN 1800 AND 3200),
    quantity_received INTEGER NOT NULL
        CHECK (quantity_received BETWEEN 1 AND 100000),
    unit_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (unit_cost_cents >= 0),
    expected_life_years INTEGER NOT NULL
        CHECK (expected_life_years BETWEEN 5 AND 80),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    storage_location TEXT NOT NULL,
    received_on TEXT NOT NULL,
    received_by_id INTEGER NOT NULL REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (supplier, supplier_batch),
    CHECK (material <> 'timber'
        OR treatment IN ('creosote', 'cca', 'untreated')),
    CHECK (material <> 'concrete' OR treatment = 'none'),
    CHECK (material <> 'steel'
        OR treatment IN ('galvanised', 'painted'))
);
CREATE TABLE ballast_jobs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    section_id INTEGER NOT NULL REFERENCES sections(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('full_renewal', 'reballasting', 'top_up',
         'sleeper_renewal', 'spot_replacement')),
    from_m INTEGER NOT NULL CHECK (from_m >= 0),
    to_m INTEGER NOT NULL CHECK (to_m > 0),
    planned_ballast_kg INTEGER NOT NULL DEFAULT 0
        CHECK (planned_ballast_kg >= 0),
    planned_sleepers INTEGER NOT NULL DEFAULT 0
        CHECK (planned_sleepers >= 0),
    planned_depth_mm INTEGER NOT NULL
        CHECK (planned_depth_mm BETWEEN 25 AND 500),
    tolerance_mm INTEGER NOT NULL DEFAULT 25
        CHECK (tolerance_mm BETWEEN 5 AND 100),
    possession_start TEXT NOT NULL,
    possession_end TEXT NOT NULL,
    supervisor_id INTEGER NOT NULL REFERENCES people(id),
    budget_cents INTEGER NOT NULL DEFAULT 0
        CHECK (budget_cents >= 0),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'approved', 'in_progress', 'completed',
         'cancelled')),
    approved_by_id INTEGER REFERENCES people(id),
    approved_at TEXT,
    started_at TEXT,
    completed_at TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    overrun_reason TEXT NOT NULL DEFAULT '',
    cancelled_at TEXT,
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (to_m > from_m),
    CHECK (possession_end > possession_start),
    CHECK (planned_ballast_kg > 0 OR planned_sleepers > 0),
    CHECK ((status IN ('approved', 'in_progress', 'completed'))
        = (approved_at IS NOT NULL AND approved_by_id IS NOT NULL)
        OR status = 'cancelled'),
    CHECK ((status IN ('in_progress', 'completed'))
        = (started_at IS NOT NULL) OR status = 'cancelled'),
    CHECK ((status = 'completed')
        = (completed_at IS NOT NULL
           AND completed_by_id IS NOT NULL)),
    CHECK ((status = 'cancelled')
        = (cancelled_at IS NOT NULL AND cancel_reason <> '')),
    CHECK (approved_at IS NULL
        OR approved_at <= possession_start),
    CHECK (started_at IS NULL
        OR (started_at >= possession_start
            AND started_at < possession_end)),
    CHECK (completed_at IS NULL OR completed_at >= started_at)
);
CREATE TABLE ballast_movements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    stockpile_id INTEGER NOT NULL
        REFERENCES ballast_stockpiles(id),
    other_stockpile_id INTEGER REFERENCES ballast_stockpiles(id),
    delivery_id INTEGER REFERENCES ballast_deliveries(id),
    job_id INTEGER REFERENCES ballast_jobs(id),
    stocktake_id INTEGER REFERENCES ballast_stocktakes(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('receipt', 'issue', 'return', 'place', 'waste',
         'transfer_out', 'transfer_in', 'stocktake_adjustment',
         'condemn')),
    quantity_kg INTEGER NOT NULL
        CHECK (quantity_kg BETWEEN 1 AND 100000000),
    pile_delta INTEGER NOT NULL DEFAULT 0,
    job_delta INTEGER NOT NULL DEFAULT 0,
    placed_delta INTEGER NOT NULL DEFAULT 0,
    wasted_delta INTEGER NOT NULL DEFAULT 0,
    disposed_delta INTEGER NOT NULL DEFAULT 0,
    value_cents INTEGER NOT NULL DEFAULT 0 CHECK (value_cents >= 0),
    at TEXT NOT NULL,
    by_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (pile_delta BETWEEN -quantity_kg AND quantity_kg),
    CHECK (job_delta BETWEEN -quantity_kg AND quantity_kg),
    CHECK (placed_delta BETWEEN 0 AND quantity_kg),
    CHECK (wasted_delta BETWEEN 0 AND quantity_kg),
    CHECK (disposed_delta BETWEEN 0 AND quantity_kg),
    CHECK (kind NOT IN ('receipt', 'transfer_out', 'transfer_in',
            'stocktake_adjustment')
        OR pile_delta + job_delta + placed_delta + wasted_delta
           + disposed_delta = pile_delta),
    CHECK (kind IN ('receipt', 'transfer_out', 'transfer_in',
            'stocktake_adjustment')
        OR pile_delta + job_delta + placed_delta + wasted_delta
           + disposed_delta = 0),
    CHECK (kind <> 'receipt'
        OR (pile_delta = quantity_kg AND delivery_id IS NOT NULL)),
    CHECK (kind <> 'issue'
        OR (pile_delta = -quantity_kg AND job_delta = quantity_kg
            AND job_id IS NOT NULL)),
    CHECK (kind <> 'return'
        OR (job_delta = -quantity_kg AND pile_delta = quantity_kg
            AND job_id IS NOT NULL)),
    CHECK (kind <> 'place'
        OR (job_delta = -quantity_kg
            AND placed_delta = quantity_kg AND job_id IS NOT NULL)),
    CHECK (kind <> 'waste'
        OR (job_delta = -quantity_kg
            AND wasted_delta = quantity_kg AND job_id IS NOT NULL
            AND reason <> '')),
    CHECK (kind <> 'transfer_out'
        OR (pile_delta = -quantity_kg
            AND other_stockpile_id IS NOT NULL
            AND other_stockpile_id <> stockpile_id)),
    CHECK (kind <> 'transfer_in'
        OR (pile_delta = quantity_kg
            AND other_stockpile_id IS NOT NULL
            AND other_stockpile_id <> stockpile_id)),
    CHECK (kind <> 'stocktake_adjustment'
        OR (stocktake_id IS NOT NULL
            AND pile_delta IN (quantity_kg, -quantity_kg))),
    CHECK (kind <> 'condemn'
        OR (pile_delta = -quantity_kg
            AND disposed_delta = quantity_kg AND reason <> ''))
);
CREATE TABLE ballast_sleeper_movements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    batch_id INTEGER NOT NULL
        REFERENCES ballast_sleeper_batches(id),
    job_id INTEGER REFERENCES ballast_jobs(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('receipt', 'issue', 'return', 'install', 'scrap_store',
         'scrap_job')),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 100000),
    store_delta INTEGER NOT NULL DEFAULT 0,
    job_delta INTEGER NOT NULL DEFAULT 0,
    installed_delta INTEGER NOT NULL DEFAULT 0,
    scrapped_delta INTEGER NOT NULL DEFAULT 0,
    at TEXT NOT NULL,
    by_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (store_delta BETWEEN -quantity AND quantity),
    CHECK (job_delta BETWEEN -quantity AND quantity),
    CHECK (installed_delta BETWEEN 0 AND quantity),
    CHECK (scrapped_delta BETWEEN 0 AND quantity),
    CHECK (kind = 'receipt'
        OR store_delta + job_delta + installed_delta
           + scrapped_delta = 0),
    CHECK (kind <> 'receipt'
        OR (store_delta = quantity AND job_id IS NULL)),
    CHECK (kind <> 'issue'
        OR (store_delta = -quantity AND job_delta = quantity
            AND job_id IS NOT NULL)),
    CHECK (kind <> 'return'
        OR (job_delta = -quantity AND store_delta = quantity
            AND job_id IS NOT NULL)),
    CHECK (kind <> 'install'
        OR (job_delta = -quantity AND installed_delta = quantity
            AND job_id IS NOT NULL)),
    CHECK (kind <> 'scrap_store'
        OR (store_delta = -quantity AND scrapped_delta = quantity
            AND reason <> '')),
    CHECK (kind <> 'scrap_job'
        OR (job_delta = -quantity AND scrapped_delta = quantity
            AND job_id IS NOT NULL AND reason <> ''))
);
CREATE TABLE ballast_profiles (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    job_id INTEGER NOT NULL REFERENCES ballast_jobs(id),
    phase TEXT NOT NULL CHECK (phase IN ('before', 'interim', 'after')),
    measured_at TEXT NOT NULL,
    measured_by_id INTEGER NOT NULL REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE ballast_profile_readings (
    id INTEGER PRIMARY KEY,
    profile_id INTEGER NOT NULL REFERENCES ballast_profiles(id),
    offset_m INTEGER NOT NULL CHECK (offset_m >= 0),
    depth_mm INTEGER NOT NULL CHECK (depth_mm BETWEEN 0 AND 800),
    cross_level_mm INTEGER NOT NULL
        CHECK (cross_level_mm BETWEEN -200 AND 200),
    shoulder_width_mm INTEGER NOT NULL
        CHECK (shoulder_width_mm BETWEEN 0 AND 2000),
    created_at TEXT NOT NULL,
    UNIQUE (profile_id, offset_m)
);
CREATE TABLE ballast_tamping_passes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    job_id INTEGER NOT NULL REFERENCES ballast_jobs(id),
    pass_number INTEGER NOT NULL CHECK (pass_number >= 1),
    machine TEXT NOT NULL,
    operator_id INTEGER NOT NULL REFERENCES people(id),
    at TEXT NOT NULL,
    from_offset_m INTEGER NOT NULL CHECK (from_offset_m >= 0),
    to_offset_m INTEGER NOT NULL CHECK (to_offset_m > 0),
    lift_mm INTEGER NOT NULL CHECK (lift_mm BETWEEN 0 AND 80),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (job_id, pass_number),
    CHECK (to_offset_m > from_offset_m)
);
CREATE TABLE ballast_settlement_readings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    job_id INTEGER NOT NULL REFERENCES ballast_jobs(id),
    offset_m INTEGER NOT NULL CHECK (offset_m >= 0),
    measured_at TEXT NOT NULL,
    measured_by_id INTEGER NOT NULL REFERENCES people(id),
    settlement_mm INTEGER NOT NULL
        CHECK (settlement_mm BETWEEN 0 AND 300),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE ballast_excavations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    job_id INTEGER NOT NULL REFERENCES ballast_jobs(id),
    quantity_kg INTEGER NOT NULL
        CHECK (quantity_kg BETWEEN 1 AND 100000000),
    depth_mm INTEGER NOT NULL CHECK (depth_mm BETWEEN 25 AND 800),
    at TEXT NOT NULL,
    by_id INTEGER NOT NULL REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE ballast_spoil_loads (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    job_id INTEGER NOT NULL REFERENCES ballast_jobs(id),
    quantity_kg INTEGER NOT NULL
        CHECK (quantity_kg BETWEEN 1 AND 45000),
    carrier TEXT NOT NULL,
    carrier_licence TEXT NOT NULL DEFAULT '',
    destination TEXT NOT NULL,
    waste_transfer_note TEXT NOT NULL UNIQUE,
    contaminated INTEGER NOT NULL DEFAULT 0
        CHECK (contaminated IN (0, 1)),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    removed_at TEXT NOT NULL,
    removed_by_id INTEGER NOT NULL REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (contaminated = 0 OR carrier_licence <> '')
);
CREATE TABLE ballast_stocktakes (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    stockpile_id INTEGER NOT NULL
        REFERENCES ballast_stockpiles(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    second_checker_id INTEGER NOT NULL REFERENCES people(id),
    counted_kg INTEGER NOT NULL CHECK (counted_kg >= 0),
    expected_kg INTEGER NOT NULL CHECK (expected_kg >= 0),
    discrepancy_kg INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'closed'
        CHECK (status IN ('open', 'closed', 'resolved')),
    at TEXT NOT NULL,
    findings TEXT NOT NULL DEFAULT '',
    recount_kg INTEGER CHECK (recount_kg >= 0),
    resolved_at TEXT,
    resolved_by_id INTEGER REFERENCES people(id),
    resolution TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (inspector_id <> second_checker_id),
    CHECK (discrepancy_kg = counted_kg - expected_kg),
    CHECK (status <> 'closed' OR discrepancy_kg = 0),
    CHECK (status <> 'open' OR discrepancy_kg <> 0),
    CHECK ((status = 'resolved')
        = (resolved_at IS NOT NULL AND resolved_by_id IS NOT NULL
           AND resolution <> '')),
    CHECK (resolved_at IS NULL OR resolved_at >= at)
);
CREATE TABLE ballast_job_costs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    job_id INTEGER NOT NULL REFERENCES ballast_jobs(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('plant', 'labour', 'haulage', 'possession', 'survey',
         'other')),
    description TEXT NOT NULL,
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    supplier TEXT NOT NULL DEFAULT '',
    incurred_on TEXT NOT NULL,
    recorded_by_id INTEGER NOT NULL REFERENCES people(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_ballast_sources_status
    ON ballast_sources(status, approval_expires_on);
CREATE INDEX idx_ballast_stockpiles_station
    ON ballast_stockpiles(station_id, status);
CREATE INDEX idx_ballast_deliveries_pile
    ON ballast_deliveries(stockpile_id, status, delivered_at);
CREATE INDEX idx_ballast_deliveries_source
    ON ballast_deliveries(source_id, status);
CREATE INDEX idx_ballast_sleeper_batches_station
    ON ballast_sleeper_batches(station_id, material);
CREATE INDEX idx_ballast_jobs_section
    ON ballast_jobs(section_id, status, possession_start);
CREATE INDEX idx_ballast_jobs_status
    ON ballast_jobs(status, possession_end);
CREATE INDEX idx_ballast_movements_pile
    ON ballast_movements(stockpile_id, kind, at);
CREATE INDEX idx_ballast_movements_job
    ON ballast_movements(job_id, kind, at);
CREATE INDEX idx_ballast_movements_delivery
    ON ballast_movements(delivery_id);
CREATE INDEX idx_ballast_sleeper_movements_batch
    ON ballast_sleeper_movements(batch_id, kind, at);
CREATE INDEX idx_ballast_sleeper_movements_job
    ON ballast_sleeper_movements(job_id, kind, at);
CREATE INDEX idx_ballast_profiles_job
    ON ballast_profiles(job_id, phase, measured_at);
CREATE INDEX idx_ballast_profile_readings_profile
    ON ballast_profile_readings(profile_id, offset_m);
CREATE INDEX idx_ballast_tamping_job
    ON ballast_tamping_passes(job_id, pass_number);
CREATE INDEX idx_ballast_settlement_job
    ON ballast_settlement_readings(job_id, offset_m, measured_at);
CREATE INDEX idx_ballast_excavations_job
    ON ballast_excavations(job_id, at);
CREATE INDEX idx_ballast_spoil_job
    ON ballast_spoil_loads(job_id, removed_at);
CREATE INDEX idx_ballast_stocktakes_pile
    ON ballast_stocktakes(stockpile_id, status, at);
CREATE INDEX idx_ballast_job_costs_job
    ON ballast_job_costs(job_id, kind, incurred_on);
"""

_MIGRATION_104 = """
-- Wheelsets and tyres: the wheelset book.  A wheelset is a
-- registered axle with its two wheels (tyred, solid or monobloc),
-- its condemning limits recorded at registration, and a status
-- machine (spare, fitted, restricted, quarantined, workshop,
-- condemned, scrapped) that measurements, axle tests, bearing
-- exams, lathe turnings and condemnations move it through.
-- Fitting is a separate assignment ledger, so a wheelset's whole
-- life under locomotives, carriages and wagons -- and every swap
-- between vehicles -- is history, while partial unique indexes
-- guarantee one open assignment per wheelset and one open
-- wheelset per host position.  Profile measurements are stored
-- per side in integer tenths of a millimetre (no floats); the
-- verdict and the breaches behind it are derived from the
-- wheelset's own limits at recording time and kept on the row.
-- Restrictions raised by a measurement, an ultrasonic axle test
-- or a bearing exam stay open until the work that clears that
-- source is recorded.  Money is integer USD cents; mileage is
-- integer metres; dates are ISO text so due comparisons are
-- lexicographic.
CREATE TABLE wheelset_units (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    serial TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('driving', 'coupled', 'pony', 'trailing', 'tender',
         'carriage', 'wagon')),
    tyre_kind TEXT NOT NULL CHECK (tyre_kind IN
        ('tyred', 'solid', 'monobloc')),
    manufacturer TEXT NOT NULL DEFAULT '',
    built_year INTEGER CHECK (built_year BETWEEN 1800 AND 2100),
    acquired_on TEXT NOT NULL,
    location TEXT NOT NULL DEFAULT '',
    nominal_diameter_tenths INTEGER NOT NULL
        CHECK (nominal_diameter_tenths BETWEEN 3000 AND 22000),
    min_diameter_tenths INTEGER NOT NULL
        CHECK (min_diameter_tenths BETWEEN 2500 AND 22000),
    current_diameter_tenths INTEGER NOT NULL
        CHECK (current_diameter_tenths BETWEEN 2500 AND 23000),
    flange_thickness_min_tenths INTEGER NOT NULL DEFAULT 220
        CHECK (flange_thickness_min_tenths BETWEEN 100 AND 400),
    flange_height_max_tenths INTEGER NOT NULL DEFAULT 360
        CHECK (flange_height_max_tenths BETWEEN 200 AND 500),
    tread_hollow_max_tenths INTEGER NOT NULL DEFAULT 50
        CHECK (tread_hollow_max_tenths BETWEEN 10 AND 200),
    back_to_back_min_tenths INTEGER NOT NULL DEFAULT 13570
        CHECK (back_to_back_min_tenths BETWEEN 10000 AND 16000),
    back_to_back_max_tenths INTEGER NOT NULL DEFAULT 13650
        CHECK (back_to_back_max_tenths BETWEEN 10000 AND 16000),
    diameter_diff_max_tenths INTEGER NOT NULL DEFAULT 20
        CHECK (diameter_diff_max_tenths BETWEEN 5 AND 100),
    measurement_interval_days INTEGER NOT NULL DEFAULT 180
        CHECK (measurement_interval_days BETWEEN 7 AND 730),
    status TEXT NOT NULL DEFAULT 'spare' CHECK (status IN
        ('spare', 'fitted', 'restricted', 'quarantined',
         'workshop', 'condemned', 'scrapped')),
    mileage_m INTEGER NOT NULL DEFAULT 0 CHECK (mileage_m >= 0),
    purchase_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (purchase_cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (min_diameter_tenths < nominal_diameter_tenths),
    CHECK (current_diameter_tenths >= min_diameter_tenths),
    CHECK (current_diameter_tenths
        <= nominal_diameter_tenths + 100),
    CHECK (back_to_back_min_tenths < back_to_back_max_tenths)
);
CREATE TABLE wheelset_assignments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    host_kind TEXT NOT NULL
        CHECK (host_kind IN ('locomotive', 'vehicle')),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    position TEXT NOT NULL,
    fitted_on TEXT NOT NULL,
    fitted_by_id INTEGER NOT NULL REFERENCES people(id),
    fitted_mileage_m INTEGER NOT NULL CHECK (fitted_mileage_m >= 0),
    removed_on TEXT,
    removed_by_id INTEGER REFERENCES people(id),
    removed_mileage_m INTEGER CHECK (removed_mileage_m >= 0),
    removal_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((host_kind = 'locomotive')
        = (locomotive_id IS NOT NULL)),
    CHECK ((host_kind = 'vehicle') = (vehicle_id IS NOT NULL)),
    CHECK ((removed_on IS NULL)
        = (removed_by_id IS NULL
           AND removed_mileage_m IS NULL)),
    CHECK (removed_on IS NULL OR removed_on >= fitted_on),
    CHECK (removed_mileage_m IS NULL
        OR removed_mileage_m >= fitted_mileage_m),
    CHECK (removed_on IS NULL OR removal_reason <> '')
);
CREATE UNIQUE INDEX idx_wheelset_assignment_open_wheelset
    ON wheelset_assignments(wheelset_id)
    WHERE removed_on IS NULL;
CREATE UNIQUE INDEX idx_wheelset_assignment_open_loco_pos
    ON wheelset_assignments(locomotive_id, position)
    WHERE removed_on IS NULL AND locomotive_id IS NOT NULL;
CREATE UNIQUE INDEX idx_wheelset_assignment_open_vehicle_pos
    ON wheelset_assignments(vehicle_id, position)
    WHERE removed_on IS NULL AND vehicle_id IS NOT NULL;
CREATE TABLE wheelset_measurements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    measured_on TEXT NOT NULL,
    measured_by_id INTEGER NOT NULL REFERENCES people(id),
    mileage_m INTEGER NOT NULL CHECK (mileage_m >= 0),
    left_diameter_tenths INTEGER NOT NULL
        CHECK (left_diameter_tenths BETWEEN 2500 AND 23000),
    right_diameter_tenths INTEGER NOT NULL
        CHECK (right_diameter_tenths BETWEEN 2500 AND 23000),
    left_flange_thickness_tenths INTEGER NOT NULL
        CHECK (left_flange_thickness_tenths BETWEEN 50 AND 500),
    right_flange_thickness_tenths INTEGER NOT NULL
        CHECK (right_flange_thickness_tenths BETWEEN 50 AND 500),
    left_flange_height_tenths INTEGER NOT NULL
        CHECK (left_flange_height_tenths BETWEEN 100 AND 600),
    right_flange_height_tenths INTEGER NOT NULL
        CHECK (right_flange_height_tenths BETWEEN 100 AND 600),
    left_tread_hollow_tenths INTEGER NOT NULL
        CHECK (left_tread_hollow_tenths BETWEEN 0 AND 300),
    right_tread_hollow_tenths INTEGER NOT NULL
        CHECK (right_tread_hollow_tenths BETWEEN 0 AND 300),
    back_to_back_tenths INTEGER NOT NULL
        CHECK (back_to_back_tenths BETWEEN 10000 AND 16000),
    verdict TEXT NOT NULL CHECK (verdict IN
        ('pass', 'monitor', 'restricted', 'quarantined',
         'condemned')),
    breaches TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE wheelset_restrictions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('monitor', 'speed_limit', 'withdrawn', 'quarantine')),
    source_kind TEXT NOT NULL CHECK (source_kind IN
        ('measurement', 'axle_test', 'bearing_exam', 'manual')),
    source_code TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL,
    max_speed_kmh INTEGER CHECK (max_speed_kmh BETWEEN 5 AND 160),
    raised_on TEXT NOT NULL,
    raised_by_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'cleared')),
    cleared_on TEXT,
    cleared_by_id INTEGER REFERENCES people(id),
    clearance TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'speed_limit') = (max_speed_kmh IS NOT NULL)),
    CHECK ((status = 'cleared')
        = (cleared_on IS NOT NULL AND cleared_by_id IS NOT NULL
           AND clearance <> '')),
    CHECK (cleared_on IS NULL OR cleared_on >= raised_on)
);
CREATE TABLE wheelset_turnings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    lathe TEXT NOT NULL,
    reason TEXT NOT NULL,
    target_diameter_tenths INTEGER NOT NULL
        CHECK (target_diameter_tenths BETWEEN 2500 AND 23000),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'in_progress', 'completed', 'cancelled')),
    planned_on TEXT NOT NULL,
    planned_by_id INTEGER NOT NULL REFERENCES people(id),
    started_on TEXT,
    operator_id INTEGER REFERENCES people(id),
    completed_on TEXT,
    before_diameter_tenths INTEGER
        CHECK (before_diameter_tenths BETWEEN 2500 AND 23000),
    after_diameter_tenths INTEGER
        CHECK (after_diameter_tenths BETWEEN 2500 AND 23000),
    after_flange_thickness_tenths INTEGER
        CHECK (after_flange_thickness_tenths BETWEEN 50 AND 500),
    after_flange_height_tenths INTEGER
        CHECK (after_flange_height_tenths BETWEEN 100 AND 600),
    after_tread_hollow_tenths INTEGER
        CHECK (after_tread_hollow_tenths BETWEEN 0 AND 300),
    after_back_to_back_tenths INTEGER
        CHECK (after_back_to_back_tenths BETWEEN 10000 AND 16000),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    cancel_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (status <> 'planned'
        OR (started_on IS NULL AND operator_id IS NULL
            AND before_diameter_tenths IS NULL)),
    CHECK (status NOT IN ('in_progress', 'completed')
        OR (started_on IS NOT NULL AND operator_id IS NOT NULL
            AND before_diameter_tenths IS NOT NULL)),
    CHECK ((status = 'completed')
        = (completed_on IS NOT NULL
           AND after_diameter_tenths IS NOT NULL
           AND after_flange_thickness_tenths IS NOT NULL
           AND after_flange_height_tenths IS NOT NULL
           AND after_tread_hollow_tenths IS NOT NULL
           AND after_back_to_back_tenths IS NOT NULL)),
    CHECK (status <> 'cancelled' OR cancel_reason <> ''),
    CHECK (started_on IS NULL OR started_on >= planned_on),
    CHECK (completed_on IS NULL OR completed_on >= started_on),
    CHECK (after_diameter_tenths IS NULL
        OR after_diameter_tenths < before_diameter_tenths)
);
CREATE TABLE wheelset_axle_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    method TEXT NOT NULL CHECK (method IN
        ('ultrasonic', 'magnetic_particle', 'dye_penetrant')),
    tested_on TEXT NOT NULL,
    tester_id INTEGER NOT NULL REFERENCES people(id),
    result TEXT NOT NULL
        CHECK (result IN ('pass', 'monitor', 'fail')),
    defect_location TEXT NOT NULL DEFAULT '',
    defect_depth_tenths INTEGER
        CHECK (defect_depth_tenths BETWEEN 1 AND 2000),
    defect_length_tenths INTEGER
        CHECK (defect_length_tenths BETWEEN 1 AND 5000),
    next_due_on TEXT,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result = 'pass'
        OR (defect_location <> ''
            AND defect_depth_tenths IS NOT NULL)),
    CHECK ((result = 'fail') = (next_due_on IS NULL)),
    CHECK (next_due_on IS NULL OR next_due_on > tested_on)
);
CREATE TABLE wheelset_bearing_exams (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    bearing_kind TEXT NOT NULL
        CHECK (bearing_kind IN ('plain', 'roller')),
    side TEXT NOT NULL CHECK (side IN ('left', 'right', 'both')),
    examined_on TEXT NOT NULL,
    examiner_id INTEGER NOT NULL REFERENCES people(id),
    clearance_tenths INTEGER NOT NULL
        CHECK (clearance_tenths BETWEEN 0 AND 500),
    clearance_limit_tenths INTEGER NOT NULL
        CHECK (clearance_limit_tenths BETWEEN 1 AND 500),
    lubricant TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL CHECK (result IN
        ('pass', 'adjust', 'replace', 'fail')),
    next_due_on TEXT,
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((result = 'fail') = (next_due_on IS NULL)),
    CHECK (next_due_on IS NULL OR next_due_on > examined_on),
    CHECK (result <> 'pass'
        OR clearance_tenths <= clearance_limit_tenths)
);
CREATE TABLE wheelset_swaps (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    host_kind TEXT NOT NULL
        CHECK (host_kind IN ('locomotive', 'vehicle')),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    position TEXT NOT NULL,
    out_wheelset_id INTEGER NOT NULL
        REFERENCES wheelset_units(id),
    in_wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    out_assignment_id INTEGER NOT NULL
        REFERENCES wheelset_assignments(id),
    in_assignment_id INTEGER NOT NULL
        REFERENCES wheelset_assignments(id),
    swapped_on TEXT NOT NULL,
    swapped_by_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL,
    mileage_m INTEGER NOT NULL CHECK (mileage_m >= 0),
    cost_cents INTEGER NOT NULL DEFAULT 0 CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((host_kind = 'locomotive')
        = (locomotive_id IS NOT NULL)),
    CHECK ((host_kind = 'vehicle') = (vehicle_id IS NOT NULL)),
    CHECK (out_wheelset_id <> in_wheelset_id)
);
CREATE TABLE wheelset_mileage_entries (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    assignment_id INTEGER REFERENCES wheelset_assignments(id),
    recorded_on TEXT NOT NULL,
    recorded_by_id INTEGER NOT NULL REFERENCES people(id),
    delta_m INTEGER NOT NULL CHECK (delta_m BETWEEN 1 AND 10000000),
    odometer_m INTEGER NOT NULL CHECK (odometer_m >= 0),
    source TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE wheelset_costs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('purchase', 'turning', 'axle_test', 'bearing_exam',
         'swap', 'transport', 'tyre', 'scrap_proceeds', 'other')),
    incurred_on TEXT NOT NULL,
    amount_cents INTEGER NOT NULL,
    source_code TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    recorded_by_id INTEGER NOT NULL REFERENCES people(id),
    created_at TEXT NOT NULL,
    CHECK (kind = 'scrap_proceeds' OR amount_cents >= 0),
    CHECK (kind <> 'scrap_proceeds' OR amount_cents <= 0)
);
CREATE UNIQUE INDEX idx_wheelset_cost_source
    ON wheelset_costs(kind, source_code)
    WHERE source_code <> '';
CREATE TABLE wheelset_condemnations (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    wheelset_id INTEGER NOT NULL REFERENCES wheelset_units(id),
    condemned_on TEXT NOT NULL,
    reason TEXT NOT NULL,
    authorised_by_id INTEGER NOT NULL REFERENCES people(id),
    witness_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'condemned' CHECK (status IN
        ('condemned', 'disposed')),
    disposal_method TEXT CHECK (disposal_method IN
        ('cut_up', 'scrap_merchant', 'sold', 'museum',
         'return_to_supplier')),
    disposed_on TEXT,
    disposed_by_id INTEGER REFERENCES people(id),
    disposal_witness_id INTEGER REFERENCES people(id),
    certificate_ref TEXT NOT NULL DEFAULT '',
    proceeds_cents INTEGER NOT NULL DEFAULT 0
        CHECK (proceeds_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (authorised_by_id <> witness_id),
    CHECK ((status = 'disposed')
        = (disposed_on IS NOT NULL AND disposed_by_id IS NOT NULL
           AND disposal_witness_id IS NOT NULL
           AND disposal_method IS NOT NULL
           AND certificate_ref <> '')),
    CHECK (disposed_by_id IS NULL
        OR disposed_by_id <> disposal_witness_id),
    CHECK (disposed_on IS NULL OR disposed_on >= condemned_on)
);
CREATE UNIQUE INDEX idx_wheelset_condemnation_live
    ON wheelset_condemnations(wheelset_id)
    WHERE status = 'condemned';
CREATE INDEX idx_wheelset_units_status
    ON wheelset_units(status, kind);
CREATE INDEX idx_wheelset_assignments_wheelset
    ON wheelset_assignments(wheelset_id, fitted_on, id);
CREATE INDEX idx_wheelset_assignments_loco
    ON wheelset_assignments(locomotive_id, removed_on);
CREATE INDEX idx_wheelset_assignments_vehicle
    ON wheelset_assignments(vehicle_id, removed_on);
CREATE INDEX idx_wheelset_measurements_wheelset
    ON wheelset_measurements(wheelset_id, measured_on, id);
CREATE INDEX idx_wheelset_restrictions_wheelset
    ON wheelset_restrictions(wheelset_id, status, raised_on);
CREATE INDEX idx_wheelset_turnings_wheelset
    ON wheelset_turnings(wheelset_id, status, planned_on);
CREATE INDEX idx_wheelset_axle_tests_wheelset
    ON wheelset_axle_tests(wheelset_id, tested_on, id);
CREATE INDEX idx_wheelset_bearing_exams_wheelset
    ON wheelset_bearing_exams(wheelset_id, examined_on, id);
CREATE INDEX idx_wheelset_swaps_out
    ON wheelset_swaps(out_wheelset_id, swapped_on);
CREATE INDEX idx_wheelset_swaps_in
    ON wheelset_swaps(in_wheelset_id, swapped_on);
CREATE INDEX idx_wheelset_mileage_wheelset
    ON wheelset_mileage_entries(wheelset_id, recorded_on, id);
CREATE INDEX idx_wheelset_costs_wheelset
    ON wheelset_costs(wheelset_id, incurred_on, id);
CREATE INDEX idx_wheelset_condemnations_wheelset
    ON wheelset_condemnations(wheelset_id, status);
"""

_MIGRATION_105 = """
-- Winter operations: snow and ice.  A season readiness plan
-- carries the checklist (ploughs, points heaters, de-icer,
-- water columns, standby crew, icicle inspections) and the
-- thresholds the rest of the book obeys: the snow depth that
-- suspends a section, the lower depth it may reopen at, and
-- the forecast temperature / snowfall that triggers standby.
-- Salt and de-icer live in named stores whose balance is
-- always SUM(delta) over winter_deicer_movements, never a
-- counter; an issue that would take the ledger negative is
-- refused inside the transaction that re-reads it.  Snowploughs
-- carry blade exams, points heaters carry tests and faults
-- (a fault is worked by manual clearing until repaired),
-- water points freeze and thaw, forecasts trigger standby
-- rosters of competent crew, clearance runs record the depth
-- before and after each pass over a section, icicle
-- inspections guard cuttings and tunnels, and a section
-- suspension reopens only on a measured depth at or below
-- the reopening threshold after a completed clearance run.
-- Depths are integer millimetres, temperatures integer
-- tenths of a degree Celsius, quantities whole kilograms or
-- litres, money integer cents, moments ISO text
-- 'YYYY-MM-DDTHH:MM' so windows compare lexicographically.
CREATE TABLE winter_plans (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    season_label TEXT NOT NULL,
    starts_on TEXT NOT NULL,
    ends_on TEXT NOT NULL,
    coordinator_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'draft' CHECK (status IN
        ('draft', 'ready', 'active', 'closed', 'cancelled')),
    suspend_depth_mm INTEGER NOT NULL DEFAULT 200
        CHECK (suspend_depth_mm BETWEEN 10 AND 5000),
    reopen_depth_mm INTEGER NOT NULL DEFAULT 100
        CHECK (reopen_depth_mm BETWEEN 0 AND 5000),
    trigger_temp_c_x10 INTEGER NOT NULL DEFAULT -20
        CHECK (trigger_temp_c_x10 BETWEEN -300 AND 100),
    trigger_snow_mm INTEGER NOT NULL DEFAULT 50
        CHECK (trigger_snow_mm BETWEEN 1 AND 5000),
    budget_cents INTEGER NOT NULL DEFAULT 0
        CHECK (budget_cents >= 0),
    ready_at TEXT,
    ready_by_id INTEGER REFERENCES people(id),
    closed_at TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_on > starts_on),
    CHECK (reopen_depth_mm < suspend_depth_mm),
    CHECK (status NOT IN ('ready', 'active', 'closed')
        OR ready_at IS NOT NULL),
    CHECK ((status IN ('closed', 'cancelled'))
        = (closed_at IS NOT NULL)),
    CHECK (status NOT IN ('closed', 'cancelled')
        OR close_reason <> '')
);
CREATE TABLE winter_plan_items (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES winter_plans(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('snowplough', 'points_heater', 'deicer_stock',
         'water_column', 'crew_standby', 'icicle_inspection',
         'salt_bin', 'shovels', 'other')),
    description TEXT NOT NULL,
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    owner_id INTEGER NOT NULL REFERENCES people(id),
    due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN
        ('pending', 'done', 'waived', 'failed')),
    completed_at TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    evidence TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    UNIQUE (plan_id, kind, description),
    CHECK (station_id IS NULL OR section_id IS NULL),
    CHECK ((status IN ('done', 'waived', 'failed'))
        = (completed_at IS NOT NULL
           AND completed_by_id IS NOT NULL)),
    CHECK (status NOT IN ('done', 'waived') OR evidence <> '')
);
CREATE TABLE winter_ploughs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('loco_mounted', 'wagon', 'rotary', 'hand')),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    home_station_id INTEGER NOT NULL REFERENCES stations(id),
    blade_width_mm INTEGER NOT NULL
        CHECK (blade_width_mm BETWEEN 100 AND 6000),
    max_depth_mm INTEGER NOT NULL
        CHECK (max_depth_mm BETWEEN 10 AND 5000),
    exam_due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'maintenance' CHECK (status IN
        ('serviceable', 'maintenance', 'defective', 'withdrawn')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (kind <> 'loco_mounted' OR locomotive_id IS NOT NULL),
    CHECK (kind <> 'wagon' OR vehicle_id IS NOT NULL),
    CHECK (locomotive_id IS NULL OR vehicle_id IS NULL)
);
CREATE TABLE winter_plough_exams (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plough_id INTEGER NOT NULL REFERENCES winter_ploughs(id),
    examined_at TEXT NOT NULL,
    examiner_id INTEGER NOT NULL REFERENCES people(id),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    blade_wear_mm INTEGER NOT NULL DEFAULT 0
        CHECK (blade_wear_mm BETWEEN 0 AND 500),
    next_due_on TEXT,
    findings TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK ((result = 'pass') = (next_due_on IS NOT NULL)),
    CHECK (next_due_on IS NULL
        OR next_due_on > substr(examined_at, 1, 10)),
    CHECK (result <> 'fail' OR findings <> '')
);
CREATE TABLE winter_heaters (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    points_label TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('electric', 'gas')),
    installed_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'working' CHECK (status IN
        ('working', 'faulty', 'isolated', 'decommissioned')),
    last_test_at TEXT,
    last_test_result TEXT
        CHECK (last_test_result IN ('pass', 'fail')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (station_id, points_label),
    CHECK ((last_test_at IS NULL) = (last_test_result IS NULL))
);
CREATE TABLE winter_heater_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    heater_id INTEGER NOT NULL REFERENCES winter_heaters(id),
    tested_at TEXT NOT NULL,
    tester_id INTEGER NOT NULL REFERENCES people(id),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    rail_temp_c_x10 INTEGER
        CHECK (rail_temp_c_x10 BETWEEN -300 AND 500),
    findings TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (result <> 'fail' OR findings <> '')
);
CREATE TABLE winter_heater_faults (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    heater_id INTEGER NOT NULL REFERENCES winter_heaters(id),
    reported_at TEXT NOT NULL,
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    fault_kind TEXT NOT NULL CHECK (fault_kind IN
        ('no_heat', 'intermittent', 'damaged', 'power_loss',
         'gas_supply', 'other')),
    severity TEXT NOT NULL DEFAULT 'major'
        CHECK (severity IN ('minor', 'major', 'serious')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN
        ('open', 'manual_clearing', 'repaired', 'isolated')),
    manual_cleared_at TEXT,
    manual_cleared_by_id INTEGER REFERENCES people(id),
    manual_clearings INTEGER NOT NULL DEFAULT 0
        CHECK (manual_clearings >= 0),
    repaired_at TEXT,
    repaired_by_id INTEGER REFERENCES people(id),
    repair_notes TEXT NOT NULL DEFAULT '',
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    created_at TEXT NOT NULL,
    CHECK ((manual_clearings > 0)
        = (manual_cleared_at IS NOT NULL
           AND manual_cleared_by_id IS NOT NULL)),
    CHECK (manual_cleared_at IS NULL
        OR manual_cleared_at >= reported_at),
    CHECK ((status = 'repaired')
        = (repaired_at IS NOT NULL
           AND repaired_by_id IS NOT NULL)),
    CHECK (repaired_at IS NULL OR repaired_at >= reported_at),
    CHECK (status <> 'repaired' OR repair_notes <> '')
);
CREATE TABLE winter_water_points (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('water_column', 'pipe', 'tank', 'trough')),
    location TEXT NOT NULL,
    lagged INTEGER NOT NULL DEFAULT 0 CHECK (lagged IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'in_service' CHECK (status IN
        ('in_service', 'frozen', 'thawing', 'isolated')),
    last_checked_at TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (station_id, kind, location)
);
CREATE TABLE winter_freeze_events (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    water_point_id INTEGER NOT NULL
        REFERENCES winter_water_points(id),
    reported_at TEXT NOT NULL,
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    temp_c_x10 INTEGER NOT NULL
        CHECK (temp_c_x10 BETWEEN -300 AND 100),
    severity TEXT NOT NULL DEFAULT 'major'
        CHECK (severity IN ('minor', 'major', 'serious')),
    status TEXT NOT NULL DEFAULT 'frozen' CHECK (status IN
        ('frozen', 'thawing', 'restored', 'isolated')),
    thaw_method TEXT NOT NULL DEFAULT '' CHECK (thaw_method IN
        ('', 'steam_lance', 'hot_water', 'lagging_repair',
         'drain_down', 'other')),
    restored_at TEXT,
    restored_by_id INTEGER REFERENCES people(id),
    burst INTEGER NOT NULL DEFAULT 0 CHECK (burst IN (0, 1)),
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'restored')
        = (restored_at IS NOT NULL
           AND restored_by_id IS NOT NULL)),
    CHECK (restored_at IS NULL OR restored_at >= reported_at),
    CHECK (status NOT IN ('thawing', 'restored')
        OR thaw_method <> '')
);
CREATE TABLE winter_deicer_stores (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    keeper_id INTEGER NOT NULL REFERENCES people(id),
    material TEXT NOT NULL CHECK (material IN
        ('rock_salt', 'deicer_fluid', 'grit', 'sand')),
    unit TEXT NOT NULL CHECK (unit IN ('kg', 'litre')),
    min_level INTEGER NOT NULL DEFAULT 500
        CHECK (min_level BETWEEN 0 AND 1000000),
    capacity INTEGER NOT NULL DEFAULT 10000
        CHECK (capacity BETWEEN 1 AND 10000000),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'closed')),
    closed_at TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (min_level <= capacity),
    CHECK (material <> 'deicer_fluid' OR unit = 'litre'),
    CHECK (material = 'deicer_fluid' OR unit = 'kg'),
    CHECK ((status = 'closed') = (closed_at IS NOT NULL)),
    CHECK (status <> 'closed' OR close_reason <> '')
);
CREATE TABLE winter_forecasts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER REFERENCES winter_plans(id),
    source TEXT NOT NULL,
    issued_at TEXT NOT NULL,
    valid_from TEXT NOT NULL,
    valid_to TEXT NOT NULL,
    min_temp_c_x10 INTEGER NOT NULL
        CHECK (min_temp_c_x10 BETWEEN -300 AND 500),
    snow_mm INTEGER NOT NULL DEFAULT 0
        CHECK (snow_mm BETWEEN 0 AND 5000),
    ice_risk TEXT NOT NULL DEFAULT 'low' CHECK (ice_risk IN
        ('low', 'moderate', 'high', 'severe')),
    wind_kmh INTEGER NOT NULL DEFAULT 0
        CHECK (wind_kmh BETWEEN 0 AND 250),
    status TEXT NOT NULL DEFAULT 'issued' CHECK (status IN
        ('issued', 'superseded', 'expired')),
    superseded_by_id INTEGER REFERENCES winter_forecasts(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (valid_to > valid_from),
    CHECK (valid_from >= issued_at),
    CHECK ((status = 'superseded')
        = (superseded_by_id IS NOT NULL))
);
CREATE TABLE winter_standby (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES winter_plans(id),
    forecast_id INTEGER NOT NULL REFERENCES winter_forecasts(id),
    station_id INTEGER NOT NULL REFERENCES stations(id),
    coordinator_id INTEGER NOT NULL REFERENCES people(id),
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'rostered' CHECK (status IN
        ('rostered', 'confirmed', 'stood_down', 'cancelled')),
    stood_down_at TEXT,
    stood_down_by_id INTEGER REFERENCES people(id),
    stand_down_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (ends_at > starts_at),
    CHECK ((status IN ('stood_down', 'cancelled'))
        = (stood_down_at IS NOT NULL
           AND stood_down_by_id IS NOT NULL)),
    CHECK (status NOT IN ('stood_down', 'cancelled')
        OR stand_down_reason <> '')
);
CREATE TABLE winter_standby_crew (
    id INTEGER PRIMARY KEY,
    standby_id INTEGER NOT NULL REFERENCES winter_standby(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    role TEXT NOT NULL CHECK (role IN
        ('driver', 'fireman', 'guard', 'signalman', 'shunter',
         'station_master', 'fitter')),
    status TEXT NOT NULL DEFAULT 'rostered' CHECK (status IN
        ('rostered', 'confirmed', 'unavailable', 'stood_down')),
    called_at TEXT,
    reported_at TEXT,
    minutes_worked INTEGER NOT NULL DEFAULT 0
        CHECK (minutes_worked BETWEEN 0 AND 10080),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (standby_id, person_id),
    CHECK (reported_at IS NULL OR called_at IS NOT NULL),
    CHECK (reported_at IS NULL OR reported_at >= called_at)
);
CREATE TABLE winter_snow_readings (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    measured_at TEXT NOT NULL,
    measured_by_id INTEGER NOT NULL REFERENCES people(id),
    depth_mm INTEGER NOT NULL CHECK (depth_mm BETWEEN 0 AND 5000),
    drift_mm INTEGER NOT NULL DEFAULT 0
        CHECK (drift_mm BETWEEN 0 AND 10000),
    temp_c_x10 INTEGER CHECK (temp_c_x10 BETWEEN -300 AND 500),
    method TEXT NOT NULL DEFAULT 'probe'
        CHECK (method IN ('probe', 'observation', 'plough_report')),
    weather_observation_id INTEGER
        REFERENCES weather_observations(id),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((station_id IS NULL) <> (section_id IS NULL)),
    CHECK (drift_mm >= depth_mm OR drift_mm = 0)
);
CREATE TABLE winter_clearance_runs (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER REFERENCES winter_plans(id),
    section_id INTEGER NOT NULL REFERENCES sections(id),
    plough_id INTEGER NOT NULL REFERENCES winter_ploughs(id),
    locomotive_id INTEGER REFERENCES locomotives(id),
    driver_id INTEGER NOT NULL REFERENCES people(id),
    guard_id INTEGER REFERENCES people(id),
    standby_id INTEGER REFERENCES winter_standby(id),
    status TEXT NOT NULL DEFAULT 'planned' CHECK (status IN
        ('planned', 'running', 'completed', 'abandoned',
         'cancelled')),
    planned_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    depth_before_mm INTEGER NOT NULL
        CHECK (depth_before_mm BETWEEN 0 AND 5000),
    depth_after_mm INTEGER
        CHECK (depth_after_mm BETWEEN 0 AND 5000),
    passes INTEGER NOT NULL DEFAULT 0
        CHECK (passes BETWEEN 0 AND 50),
    result TEXT CHECK (result IN ('cleared', 'partial', 'failed')),
    deicer_store_id INTEGER REFERENCES winter_deicer_stores(id),
    deicer_quantity INTEGER NOT NULL DEFAULT 0
        CHECK (deicer_quantity BETWEEN 0 AND 1000000),
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    abandon_reason TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (driver_id <> guard_id OR guard_id IS NULL),
    CHECK ((status IN ('running', 'completed', 'abandoned'))
        = (started_at IS NOT NULL)),
    CHECK ((status IN ('completed', 'abandoned'))
        = (finished_at IS NOT NULL)),
    CHECK (started_at IS NULL OR started_at >= planned_at),
    CHECK (finished_at IS NULL OR finished_at >= started_at),
    CHECK ((status = 'completed')
        = (depth_after_mm IS NOT NULL AND result IS NOT NULL
           AND passes >= 1)),
    CHECK (status <> 'completed'
        OR depth_after_mm <= depth_before_mm),
    CHECK (result <> 'cleared' OR depth_after_mm < depth_before_mm),
    CHECK ((deicer_quantity > 0) = (deicer_store_id IS NOT NULL)),
    CHECK (status NOT IN ('abandoned', 'cancelled')
        OR abandon_reason <> '')
);
CREATE TABLE winter_deicer_movements (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    store_id INTEGER NOT NULL REFERENCES winter_deicer_stores(id),
    other_store_id INTEGER REFERENCES winter_deicer_stores(id),
    run_id INTEGER REFERENCES winter_clearance_runs(id),
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('receipt', 'issue', 'return', 'spoilage',
         'transfer_out', 'transfer_in', 'stocktake_adjustment')),
    quantity INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND 1000000),
    delta INTEGER NOT NULL,
    unit_cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (unit_cost_cents >= 0),
    at TEXT NOT NULL,
    by_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (delta BETWEEN -quantity AND quantity),
    CHECK (kind NOT IN ('receipt', 'return', 'transfer_in')
        OR delta = quantity),
    CHECK (kind NOT IN ('issue', 'spoilage', 'transfer_out')
        OR delta = -quantity),
    CHECK (kind <> 'stocktake_adjustment'
        OR delta IN (quantity, -quantity)),
    CHECK (kind NOT IN ('transfer_out', 'transfer_in')
        OR other_store_id IS NOT NULL),
    CHECK (other_store_id IS NULL OR other_store_id <> store_id),
    CHECK (kind NOT IN ('spoilage', 'stocktake_adjustment')
        OR reason <> '')
);
CREATE TABLE winter_ice_inspections (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    location_kind TEXT NOT NULL CHECK (location_kind IN
        ('cutting', 'tunnel', 'bridge', 'platform', 'points')),
    location TEXT NOT NULL,
    inspected_at TEXT NOT NULL,
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    icicle_max_mm INTEGER NOT NULL DEFAULT 0
        CHECK (icicle_max_mm BETWEEN 0 AND 5000),
    ice_on_rail INTEGER NOT NULL DEFAULT 0
        CHECK (ice_on_rail IN (0, 1)),
    risk TEXT NOT NULL CHECK (risk IN
        ('low', 'moderate', 'high')),
    action TEXT NOT NULL DEFAULT 'monitor' CHECK (action IN
        ('none', 'knocked_down', 'monitor', 'close_section')),
    status TEXT NOT NULL DEFAULT 'open' CHECK (status IN
        ('open', 'monitoring', 'cleared')),
    next_due_at TEXT,
    cleared_at TEXT,
    cleared_by_id INTEGER REFERENCES people(id),
    cost_cents INTEGER NOT NULL DEFAULT 0
        CHECK (cost_cents >= 0),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((station_id IS NULL) <> (section_id IS NULL)),
    CHECK (risk <> 'high' OR action <> 'none'),
    CHECK ((status = 'cleared')
        = (cleared_at IS NOT NULL AND cleared_by_id IS NOT NULL)),
    CHECK (cleared_at IS NULL OR cleared_at >= inspected_at),
    CHECK (next_due_at IS NULL OR next_due_at > inspected_at)
);
CREATE TABLE winter_suspensions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER REFERENCES winter_plans(id),
    section_id INTEGER REFERENCES sections(id),
    decided_by_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL CHECK (reason IN
        ('snow_depth', 'drifting', 'ice', 'frozen_points',
         'icicles', 'other')),
    depth_mm INTEGER NOT NULL CHECK (depth_mm BETWEEN 0 AND 5000),
    suspended_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'suspended' CHECK (status IN
        ('suspended', 'reopened', 'cancelled')),
    reopened_at TEXT,
    reopened_by_id INTEGER REFERENCES people(id),
    reopen_depth_mm INTEGER
        CHECK (reopen_depth_mm BETWEEN 0 AND 5000),
    clearance_run_id INTEGER REFERENCES winter_clearance_runs(id),
    speed_limit_kmh INTEGER
        CHECK (speed_limit_kmh BETWEEN 5 AND 160),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'reopened')
        = (reopened_at IS NOT NULL
           AND reopened_by_id IS NOT NULL
           AND reopen_depth_mm IS NOT NULL)),
    CHECK (reopened_at IS NULL OR reopened_at > suspended_at),
    CHECK (status <> 'reopened'
        OR reopen_depth_mm <= depth_mm)
);
CREATE TABLE winter_reviews (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    plan_id INTEGER NOT NULL REFERENCES winter_plans(id),
    chair_id INTEGER NOT NULL REFERENCES people(id),
    event_from TEXT NOT NULL,
    event_to TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'finalised')),
    findings TEXT NOT NULL DEFAULT '',
    finalised_at TEXT,
    finalised_by_id INTEGER REFERENCES people(id),
    created_at TEXT NOT NULL,
    CHECK (event_to > event_from),
    CHECK ((status = 'finalised')
        = (finalised_at IS NOT NULL
           AND finalised_by_id IS NOT NULL)),
    CHECK (status <> 'finalised' OR findings <> '')
);
CREATE TABLE winter_review_actions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    review_id INTEGER NOT NULL REFERENCES winter_reviews(id),
    title TEXT NOT NULL,
    owner_id INTEGER NOT NULL REFERENCES people(id),
    due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'done', 'waived')),
    completed_at TEXT,
    completed_by_id INTEGER REFERENCES people(id),
    completion TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status IN ('done', 'waived'))
        = (completed_at IS NOT NULL
           AND completed_by_id IS NOT NULL)),
    CHECK (status NOT IN ('done', 'waived') OR completion <> '')
);
CREATE INDEX idx_winter_plans_status
    ON winter_plans(status, starts_on);
CREATE INDEX idx_winter_plan_items_plan
    ON winter_plan_items(plan_id, status, due_on);
CREATE INDEX idx_winter_ploughs_status
    ON winter_ploughs(status, exam_due_on);
CREATE INDEX idx_winter_plough_exams_plough
    ON winter_plough_exams(plough_id, examined_at);
CREATE INDEX idx_winter_heaters_station
    ON winter_heaters(station_id, status);
CREATE INDEX idx_winter_heater_faults_heater
    ON winter_heater_faults(heater_id, status);
CREATE INDEX idx_winter_water_points_station
    ON winter_water_points(station_id, status);
CREATE INDEX idx_winter_freeze_events_point
    ON winter_freeze_events(water_point_id, status);
CREATE INDEX idx_winter_deicer_stores_station
    ON winter_deicer_stores(station_id, status);
CREATE INDEX idx_winter_deicer_movements_store
    ON winter_deicer_movements(store_id, at, id);
CREATE INDEX idx_winter_forecasts_valid
    ON winter_forecasts(status, valid_from, valid_to);
CREATE INDEX idx_winter_standby_window
    ON winter_standby(status, starts_at, ends_at);
CREATE INDEX idx_winter_standby_crew_person
    ON winter_standby_crew(person_id, status);
CREATE INDEX idx_winter_snow_readings_section
    ON winter_snow_readings(section_id, measured_at, id);
CREATE INDEX idx_winter_snow_readings_station
    ON winter_snow_readings(station_id, measured_at, id);
CREATE INDEX idx_winter_clearance_runs_section
    ON winter_clearance_runs(section_id, status, planned_at);
CREATE INDEX idx_winter_clearance_runs_plough
    ON winter_clearance_runs(plough_id, status);
CREATE INDEX idx_winter_ice_inspections_section
    ON winter_ice_inspections(section_id, status, risk);
CREATE INDEX idx_winter_suspensions_section
    ON winter_suspensions(section_id, status);
CREATE INDEX idx_winter_reviews_plan
    ON winter_reviews(plan_id, status);
CREATE INDEX idx_winter_review_actions_review
    ON winter_review_actions(review_id, status, due_on);
"""


_MIGRATION_106 = """
CREATE TABLE fleet_forecasts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    from_date TEXT NOT NULL,
    weeks INTEGER NOT NULL CHECK (weeks BETWEEN 1 AND 26),
    required_locomotives INTEGER NOT NULL
        CHECK (required_locomotives BETWEEN 0 AND 50),
    required_carriages INTEGER NOT NULL
        CHECK (required_carriages BETWEEN 0 AND 200),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'published', 'superseded', 'discarded')),
    notes TEXT NOT NULL DEFAULT '',
    published_at TEXT,
    created_at TEXT NOT NULL,
    CHECK (required_locomotives > 0 OR required_carriages > 0),
    CHECK ((status IN ('published', 'superseded'))
        = (published_at IS NOT NULL))
);
CREATE TABLE fleet_forecast_lines (
    id INTEGER PRIMARY KEY,
    forecast_id INTEGER NOT NULL REFERENCES fleet_forecasts(id),
    asset_kind TEXT NOT NULL CHECK (asset_kind IN ('locomotive', 'vehicle')),
    locomotive_id INTEGER REFERENCES locomotives(id),
    vehicle_id INTEGER REFERENCES vehicles(id),
    asset_class TEXT NOT NULL
        CHECK (asset_class IN ('locomotive', 'carriage', 'brake_van',
            'wagon', 'van')),
    week_start TEXT NOT NULL,
    verdict TEXT NOT NULL
        CHECK (verdict IN ('available', 'at_risk', 'unavailable')),
    reasons TEXT NOT NULL DEFAULT '',
    CHECK ((asset_kind = 'locomotive')
        = (locomotive_id IS NOT NULL AND vehicle_id IS NULL)),
    CHECK ((asset_kind = 'vehicle')
        = (vehicle_id IS NOT NULL AND locomotive_id IS NULL)),
    CHECK ((asset_kind = 'locomotive') = (asset_class = 'locomotive'))
);
CREATE INDEX idx_fleet_forecasts_status
    ON fleet_forecasts(status, from_date);
CREATE INDEX idx_fleet_forecast_lines_forecast
    ON fleet_forecast_lines(forecast_id, week_start, verdict);
"""


_MIGRATION_107 = """
CREATE TABLE recruitment_campaigns (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    target_role TEXT NOT NULL,
    target_count INTEGER NOT NULL CHECK (target_count BETWEEN 1 AND 200),
    opens_on TEXT NOT NULL,
    closes_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'open', 'closed', 'cancelled')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (closes_on > opens_on)
);
CREATE TABLE recruitment_applicants (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    campaign_id INTEGER NOT NULL REFERENCES recruitment_campaigns(id),
    name TEXT NOT NULL,
    contact TEXT NOT NULL,
    source TEXT NOT NULL
        CHECK (source IN ('word_of_mouth', 'website', 'open_day',
            'member', 'social', 'press', 'other')),
    stage TEXT NOT NULL DEFAULT 'applied'
        CHECK (stage IN ('applied', 'screened', 'induction', 'trial',
            'waitlisted', 'accepted', 'rejected', 'withdrawn')),
    applied_on TEXT NOT NULL,
    stage_changed_on TEXT NOT NULL,
    person_id INTEGER REFERENCES people(id),
    decision_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (stage_changed_on >= applied_on),
    CHECK ((stage = 'accepted') = (person_id IS NOT NULL)),
    CHECK (stage NOT IN ('rejected', 'withdrawn')
        OR decision_reason <> '')
);
CREATE TABLE recruitment_events (
    id INTEGER PRIMARY KEY,
    applicant_id INTEGER NOT NULL REFERENCES recruitment_applicants(id),
    from_stage TEXT
        CHECK (from_stage IN ('applied', 'screened', 'induction',
            'trial', 'waitlisted', 'accepted', 'rejected', 'withdrawn')),
    to_stage TEXT NOT NULL
        CHECK (to_stage IN ('applied', 'screened', 'induction',
            'trial', 'waitlisted', 'accepted', 'rejected', 'withdrawn')),
    on_date TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((from_stage IS NULL) = (to_stage = 'applied'))
);
CREATE INDEX idx_recruitment_campaigns_status
    ON recruitment_campaigns(status, opens_on);
CREATE INDEX idx_recruitment_applicants_campaign
    ON recruitment_applicants(campaign_id, stage, applied_on);
CREATE INDEX idx_recruitment_events_applicant
    ON recruitment_events(applicant_id, on_date, id);
"""

_MIGRATION_108 = """
CREATE TABLE retention_awards (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    milestone_years INTEGER NOT NULL
        CHECK (milestone_years IN (1, 5, 10, 15, 20, 25, 30, 40, 50)),
    awarded_on TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE (person_id, milestone_years)
);
CREATE TABLE retention_checkins (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    person_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('check_in', 'return_plan', 'mentor', 'exit_interview')),
    outcome TEXT NOT NULL CHECK (outcome IN
        ('continuing', 'reduced_hours', 'returning', 'undecided',
         'leaving', 'left')),
    on_date TEXT NOT NULL,
    mentor_id INTEGER REFERENCES people(id),
    follow_up_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'mentor') = (mentor_id IS NOT NULL)),
    CHECK (mentor_id IS NULL OR mentor_id <> person_id),
    CHECK (follow_up_on IS NULL OR follow_up_on >= on_date),
    CHECK (kind <> 'return_plan' OR follow_up_on IS NOT NULL)
);
CREATE INDEX idx_retention_awards_person
    ON retention_awards(person_id, milestone_years);
CREATE INDEX idx_retention_checkins_person
    ON retention_checkins(person_id, on_date);
CREATE INDEX idx_retention_checkins_follow_up
    ON retention_checkins(follow_up_on) WHERE follow_up_on IS NOT NULL;
"""


_MIGRATION_109 = """
CREATE TABLE lifecycle_funds (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    target_cents INTEGER NOT NULL CHECK (target_cents > 0),
    cycle_start_on TEXT NOT NULL,
    interval_months INTEGER NOT NULL
        CHECK (interval_months BETWEEN 6 AND 240),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'closed')),
    closed_on TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'closed') = (closed_on IS NOT NULL)),
    CHECK (status <> 'closed' OR close_reason <> '')
);
CREATE UNIQUE INDEX idx_lifecycle_fund_active
    ON lifecycle_funds(locomotive_id) WHERE status = 'active';
CREATE TABLE lifecycle_movements (
    id INTEGER PRIMARY KEY,
    fund_id INTEGER NOT NULL REFERENCES lifecycle_funds(id),
    kind TEXT NOT NULL CHECK (kind IN ('contribution', 'release')),
    amount_cents INTEGER NOT NULL CHECK (amount_cents > 0),
    on_date TEXT NOT NULL,
    project_id INTEGER REFERENCES overhaul_projects(id),
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((kind = 'release') = (project_id IS NOT NULL))
);
CREATE INDEX idx_lifecycle_movements_fund
    ON lifecycle_movements(fund_id, on_date, id);
CREATE INDEX idx_lifecycle_movements_project
    ON lifecycle_movements(project_id) WHERE project_id IS NOT NULL;
"""


_MIGRATION_110 = """
CREATE TABLE fare_reviews (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    baseline_from TEXT NOT NULL,
    baseline_to TEXT NOT NULL,
    elasticity_x100 INTEGER NOT NULL
        CHECK (elasticity_x100 BETWEEN -300 AND 0),
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'approved', 'applied', 'rejected')),
    applied_on TEXT,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (baseline_to >= baseline_from),
    CHECK ((status = 'applied') = (applied_on IS NOT NULL))
);
CREATE TABLE fare_review_lines (
    id INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL REFERENCES fare_reviews(id),
    fare_id INTEGER NOT NULL REFERENCES fares(id),
    current_cents INTEGER NOT NULL CHECK (current_cents >= 0),
    proposed_cents INTEGER NOT NULL CHECK (proposed_cents >= 0),
    baseline_bookings INTEGER NOT NULL DEFAULT 0
        CHECK (baseline_bookings >= 0),
    baseline_passengers INTEGER NOT NULL DEFAULT 0
        CHECK (baseline_passengers >= 0),
    baseline_revenue_cents INTEGER NOT NULL DEFAULT 0
        CHECK (baseline_revenue_cents >= 0),
    UNIQUE (review_id, fare_id),
    CHECK (proposed_cents <> current_cents)
);
CREATE INDEX idx_fare_reviews_status
    ON fare_reviews(status, baseline_from);
CREATE INDEX idx_fare_review_lines_review
    ON fare_review_lines(review_id, id);
"""


_MIGRATION_111 = """
CREATE TABLE risk_hazards (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    category TEXT NOT NULL CHECK (category IN
        ('derailment', 'collision', 'spad', 'near_miss',
         'level_crossing', 'trespass', 'passenger_injury',
         'staff_injury', 'fire', 'infrastructure_failure', 'other')),
    station_id INTEGER REFERENCES stations(id),
    section_id INTEGER REFERENCES sections(id),
    owner_id INTEGER NOT NULL REFERENCES people(id),
    likelihood INTEGER NOT NULL CHECK (likelihood BETWEEN 1 AND 5),
    severity INTEGER NOT NULL CHECK (severity BETWEEN 1 AND 5),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'mitigating', 'accepted', 'closed')),
    review_due_on TEXT NOT NULL,
    accepted_reason TEXT NOT NULL DEFAULT '',
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (station_id IS NULL OR section_id IS NULL),
    CHECK (status <> 'accepted' OR accepted_reason <> '')
);
CREATE TABLE risk_controls (
    id INTEGER PRIMARY KEY,
    hazard_id INTEGER NOT NULL REFERENCES risk_hazards(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('elimination', 'engineering', 'administrative', 'ppe')),
    description TEXT NOT NULL,
    added_on TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE risk_reviews (
    id INTEGER PRIMARY KEY,
    hazard_id INTEGER NOT NULL REFERENCES risk_hazards(id),
    reviewer_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    residual_likelihood INTEGER NOT NULL
        CHECK (residual_likelihood BETWEEN 1 AND 5),
    residual_severity INTEGER NOT NULL
        CHECK (residual_severity BETWEEN 1 AND 5),
    decision TEXT NOT NULL
        CHECK (decision IN ('continue', 'escalate', 'accept', 'close')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_risk_hazards_status
    ON risk_hazards(status, review_due_on);
CREATE INDEX idx_risk_controls_hazard ON risk_controls(hazard_id, id);
CREATE INDEX idx_risk_reviews_hazard
    ON risk_reviews(hazard_id, on_date, id);
"""


_MIGRATION_112 = """
CREATE TABLE succession_plans (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN
        ('driver', 'fireman', 'guard', 'signalman', 'shunter',
         'ticket_inspector', 'station_master', 'fitter',
         'structures_examiner', 'signalling_technician',
         'drone_pilot')),
    candidate_id INTEGER NOT NULL REFERENCES people(id),
    mentor_id INTEGER NOT NULL REFERENCES people(id),
    target_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'in_training', 'ready',
                          'abandoned')),
    notes TEXT NOT NULL DEFAULT '',
    closed_on TEXT,
    created_at TEXT NOT NULL,
    CHECK (candidate_id <> mentor_id),
    CHECK ((status IN ('ready', 'abandoned')) = (closed_on IS NOT NULL))
);
CREATE UNIQUE INDEX idx_succession_live_plan
    ON succession_plans(candidate_id, role)
    WHERE status IN ('planned', 'in_training');
CREATE INDEX idx_succession_plans_role
    ON succession_plans(role, status, target_on);
"""


_MIGRATION_113 = """
CREATE TABLE adoption_groups (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    lead_id INTEGER NOT NULL REFERENCES people(id),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'paused', 'ended')),
    started_on TEXT NOT NULL,
    ended_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status = 'ended') = (ended_on IS NOT NULL))
);
CREATE UNIQUE INDEX idx_adoption_one_group_per_station
    ON adoption_groups(station_id) WHERE status IN ('active', 'paused');
CREATE TABLE adoption_tasks (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    group_id INTEGER NOT NULL REFERENCES adoption_groups(id),
    title TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN
        ('gardening', 'cleaning', 'painting', 'posters', 'litter',
         'planters', 'inspection', 'other')),
    due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'done', 'cancelled')),
    completed_on TEXT,
    volunteers INTEGER NOT NULL DEFAULT 0 CHECK (volunteers >= 0),
    volunteer_minutes INTEGER NOT NULL DEFAULT 0
        CHECK (volunteer_minutes >= 0),
    created_at TEXT NOT NULL,
    CHECK ((status = 'done') = (completed_on IS NOT NULL)),
    CHECK (status <> 'done' OR (volunteers > 0
        AND volunteer_minutes > 0))
);
CREATE TABLE adoption_inspections (
    id INTEGER PRIMARY KEY,
    group_id INTEGER NOT NULL REFERENCES adoption_groups(id),
    inspector_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    score INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX idx_adoption_tasks_group
    ON adoption_tasks(group_id, status, due_on);
CREATE INDEX idx_adoption_inspections_group
    ON adoption_inspections(group_id, on_date, id);
"""


_MIGRATION_114 = """
CREATE TABLE actors (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL UNIQUE,
    role TEXT NOT NULL CHECK (role IN ('admin', 'operator', 'viewer')),
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'suspended')),
    person_id INTEGER REFERENCES people(id),
    created_on TEXT NOT NULL,
    suspended_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status = 'suspended') = (suspended_on IS NOT NULL))
);
CREATE TABLE actor_events (
    id INTEGER PRIMARY KEY,
    actor_id INTEGER NOT NULL REFERENCES actors(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('registered', 'role_changed', 'suspended', 'reinstated')),
    from_role TEXT CHECK (from_role IN ('admin', 'operator', 'viewer')),
    to_role TEXT CHECK (to_role IN ('admin', 'operator', 'viewer')),
    by_actor TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX idx_actors_status_role ON actors(status, role);
CREATE INDEX idx_actor_events_actor ON actor_events(actor_id, id);
"""


_MIGRATION_115 = """
CREATE TABLE brake_tests (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    tester_id INTEGER NOT NULL REFERENCES people(id),
    kind TEXT NOT NULL
        CHECK (kind IN ('continuity', 'leakage', 'full')),
    on_date TEXT NOT NULL,
    vehicles_count INTEGER NOT NULL CHECK (vehicles_count BETWEEN 0 AND 60),
    created_deci INTEGER NOT NULL CHECK (created_deci BETWEEN 0 AND 300),
    held_deci INTEGER NOT NULL CHECK (held_deci BETWEEN 0 AND 300),
    held_minutes INTEGER NOT NULL CHECK (held_minutes BETWEEN 1 AND 120),
    result TEXT NOT NULL CHECK (result IN ('pass', 'fail')),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (held_deci <= created_deci)
);
CREATE TABLE brake_test_vehicles (
    id INTEGER PRIMARY KEY,
    test_id INTEGER NOT NULL REFERENCES brake_tests(id),
    vehicle_id INTEGER NOT NULL REFERENCES vehicles(id),
    piston_travel_mm INTEGER NOT NULL
        CHECK (piston_travel_mm BETWEEN 0 AND 400),
    cylinder_ok INTEGER NOT NULL CHECK (cylinder_ok IN (0, 1)),
    handbrake_ok INTEGER NOT NULL CHECK (handbrake_ok IN (0, 1)),
    UNIQUE (test_id, vehicle_id)
);
CREATE TABLE brake_restrictions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    test_id INTEGER NOT NULL REFERENCES brake_tests(id),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
        CHECK (status IN ('active', 'lifted')),
    placed_on TEXT NOT NULL,
    lifted_on TEXT,
    lifted_by_test_id INTEGER REFERENCES brake_tests(id),
    created_at TEXT NOT NULL,
    CHECK ((status = 'lifted') = (lifted_on IS NOT NULL)),
    CHECK ((status = 'lifted') = (lifted_by_test_id IS NOT NULL))
);
CREATE UNIQUE INDEX idx_brake_one_live_restriction
    ON brake_restrictions(locomotive_id) WHERE status = 'active';
CREATE INDEX idx_brake_tests_loco
    ON brake_tests(locomotive_id, on_date, id);
CREATE INDEX idx_brake_test_vehicles_test
    ON brake_test_vehicles(test_id, id);
"""

_MIGRATION_116 = """
CREATE TABLE rule_amendments (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    section TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK (status IN ('draft', 'issued', 'superseded', 'withdrawn')),
    issued_on TEXT,
    effective_on TEXT,
    supersedes_id INTEGER REFERENCES rule_amendments(id),
    created_at TEXT NOT NULL,
    CHECK ((status IN ('issued', 'superseded'))
        = (issued_on IS NOT NULL)),
    CHECK ((issued_on IS NULL) = (effective_on IS NULL)),
    CHECK (effective_on IS NULL OR effective_on >= issued_on)
);
CREATE TABLE rule_amendment_roles (
    id INTEGER PRIMARY KEY,
    amendment_id INTEGER NOT NULL REFERENCES rule_amendments(id),
    role TEXT NOT NULL CHECK (role IN
        ('driver', 'fireman', 'guard', 'signalman', 'shunter',
         'ticket_inspector', 'station_master')),
    UNIQUE (amendment_id, role)
);
CREATE TABLE rule_acknowledgements (
    id INTEGER PRIMARY KEY,
    amendment_id INTEGER NOT NULL REFERENCES rule_amendments(id),
    person_id INTEGER NOT NULL REFERENCES people(id),
    ack_on TEXT NOT NULL,
    method TEXT NOT NULL
        CHECK (method IN ('signed', 'briefed', 'assessed')),
    created_at TEXT NOT NULL,
    UNIQUE (amendment_id, person_id)
);
CREATE INDEX idx_rule_amendments_status
    ON rule_amendments(status, effective_on);
CREATE INDEX idx_rule_acks_amendment
    ON rule_acknowledgements(amendment_id, id);
"""

_MIGRATION_117 = """
CREATE TABLE ticket_stock_books (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    station_id INTEGER NOT NULL REFERENCES stations(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('adult', 'child', 'family', 'rover', 'platform', 'dog')),
    serial_from INTEGER NOT NULL CHECK (serial_from >= 1),
    serial_to INTEGER NOT NULL CHECK (serial_to >= serial_from),
    next_serial INTEGER NOT NULL
        CHECK (next_serial >= serial_from
            AND next_serial <= serial_to + 1),
    face_cents INTEGER NOT NULL CHECK (face_cents >= 0),
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'exhausted', 'closed')),
    opened_on TEXT NOT NULL,
    closed_on TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((status = 'closed') = (closed_on IS NOT NULL)),
    CHECK (status <> 'exhausted' OR next_serial = serial_to + 1)
);
CREATE TABLE ticket_stock_movements (
    id INTEGER PRIMARY KEY,
    book_id INTEGER NOT NULL REFERENCES ticket_stock_books(id),
    kind TEXT NOT NULL CHECK (kind IN ('issue', 'spoil')),
    serial_from INTEGER NOT NULL CHECK (serial_from >= 1),
    serial_to INTEGER NOT NULL CHECK (serial_to >= serial_from),
    quantity INTEGER NOT NULL CHECK (quantity >= 1),
    person_id INTEGER NOT NULL REFERENCES people(id),
    reason TEXT NOT NULL DEFAULT '',
    on_date TEXT NOT NULL,
    created_at TEXT NOT NULL,
    CHECK (quantity = serial_to - serial_from + 1),
    CHECK (kind <> 'spoil' OR reason <> '')
);
CREATE TABLE ticket_stock_counts (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    book_id INTEGER NOT NULL REFERENCES ticket_stock_books(id),
    counted_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    expected_remaining INTEGER NOT NULL CHECK (expected_remaining >= 0),
    counted_remaining INTEGER NOT NULL CHECK (counted_remaining >= 0),
    status TEXT NOT NULL
        CHECK (status IN ('agreed', 'discrepancy', 'resolved')),
    resolution TEXT NOT NULL DEFAULT '',
    resolved_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status = 'resolved') = (resolved_on IS NOT NULL)),
    CHECK (status <> 'agreed'
        OR counted_remaining = expected_remaining),
    CHECK (status = 'agreed'
        OR counted_remaining <> expected_remaining)
);
CREATE INDEX idx_ticket_stock_books_station
    ON ticket_stock_books(station_id, kind, serial_from);
CREATE INDEX idx_ticket_stock_movements_book
    ON ticket_stock_movements(book_id, id);
CREATE INDEX idx_ticket_stock_counts_book
    ON ticket_stock_counts(book_id, status, id);
"""

_MIGRATION_118 = """
CREATE TABLE boiler_water_samples (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    sampled_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    ph_tenths INTEGER NOT NULL CHECK (ph_tenths BETWEEN 0 AND 140),
    alkalinity_tenths INTEGER NOT NULL
        CHECK (alkalinity_tenths BETWEEN 0 AND 100000),
    hardness_ppm INTEGER NOT NULL CHECK (hardness_ppm >= 0),
    tds_ppm INTEGER NOT NULL CHECK (tds_ppm >= 0),
    in_spec INTEGER NOT NULL CHECK (in_spec IN (0, 1)),
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE boiler_water_actions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    locomotive_id INTEGER NOT NULL REFERENCES locomotives(id),
    sample_id INTEGER NOT NULL REFERENCES boiler_water_samples(id),
    reason TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'closed')),
    opened_on TEXT NOT NULL,
    closed_on TEXT,
    closed_by_sample_id INTEGER REFERENCES boiler_water_samples(id),
    created_at TEXT NOT NULL,
    CHECK ((status = 'closed') = (closed_on IS NOT NULL)),
    CHECK ((status = 'closed') = (closed_by_sample_id IS NOT NULL))
);
CREATE TABLE boiler_water_treatments (
    id INTEGER PRIMARY KEY,
    action_id INTEGER NOT NULL REFERENCES boiler_water_actions(id),
    kind TEXT NOT NULL
        CHECK (kind IN ('dose', 'blowdown', 'washout', 'inspect')),
    quantity_ml INTEGER NOT NULL DEFAULT 0 CHECK (quantity_ml >= 0),
    person_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK (kind <> 'dose' OR quantity_ml > 0)
);
CREATE UNIQUE INDEX idx_water_one_open_action
    ON boiler_water_actions(locomotive_id) WHERE status = 'open';
CREATE INDEX idx_boiler_water_samples_loco
    ON boiler_water_samples(locomotive_id, on_date, id);
CREATE INDEX idx_boiler_water_treatments_action
    ON boiler_water_treatments(action_id, id);
"""

_MIGRATION_119 = """
CREATE TABLE trespass_incidents (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL CHECK (kind IN
        ('trespass', 'vandalism', 'theft', 'obstruction',
         'livestock', 'vehicle', 'other')),
    section_id INTEGER REFERENCES sections(id),
    station_id INTEGER REFERENCES stations(id),
    reported_by_id INTEGER NOT NULL REFERENCES people(id),
    on_date TEXT NOT NULL,
    description TEXT NOT NULL,
    trains_affected INTEGER NOT NULL DEFAULT 0
        CHECK (trains_affected >= 0),
    delay_minutes INTEGER NOT NULL DEFAULT 0 CHECK (delay_minutes >= 0),
    police_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'closed', 'no_further_action')),
    closed_on TEXT,
    close_reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    CHECK ((section_id IS NULL) <> (station_id IS NULL)),
    CHECK ((status = 'open') = (closed_on IS NULL)),
    CHECK (delay_minutes = 0 OR trains_affected > 0)
);
CREATE TABLE trespass_actions (
    id INTEGER PRIMARY KEY,
    code TEXT NOT NULL UNIQUE,
    incident_id INTEGER NOT NULL REFERENCES trespass_incidents(id),
    kind TEXT NOT NULL CHECK (kind IN
        ('fence_repair', 'signage', 'vegetation', 'patrol',
         'lighting', 'police_liaison', 'other')),
    title TEXT NOT NULL,
    owner_id INTEGER NOT NULL REFERENCES people(id),
    due_on TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'planned'
        CHECK (status IN ('planned', 'done', 'cancelled')),
    completed_on TEXT,
    created_at TEXT NOT NULL,
    CHECK ((status = 'done') = (completed_on IS NOT NULL))
);
CREATE INDEX idx_trespass_incidents_place
    ON trespass_incidents(section_id, station_id, on_date);
CREATE INDEX idx_trespass_actions_incident
    ON trespass_actions(incident_id, status, due_on);
"""


_MIGRATION_120 = """
CREATE TABLE actor_policy (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    require_registry INTEGER NOT NULL DEFAULT 0
        CHECK (require_registry IN (0, 1)),
    updated_by TEXT NOT NULL DEFAULT '',
    updated_on TEXT,
    created_at TEXT NOT NULL
);
INSERT INTO actor_policy (id, require_registry, created_at)
    VALUES (1, 0, '1970-01-01T00:00:00+00:00');
"""

MIGRATIONS: tuple[tuple[int, str], ...] = (
    (1, _MIGRATION_1),
    (2, _MIGRATION_2),
    (3, _MIGRATION_3),
    (4, _MIGRATION_4),
    (5, _MIGRATION_5),
    (6, _MIGRATION_6),
    (7, _MIGRATION_7),
    (8, _MIGRATION_8),
    (9, _MIGRATION_9),
    (10, _MIGRATION_10),
    (11, _MIGRATION_11),
    (12, _MIGRATION_12),
    (13, _MIGRATION_13),
    (14, _MIGRATION_14),
    (15, _MIGRATION_15),
    (16, _MIGRATION_16),
    (17, _MIGRATION_17),
    (18, _MIGRATION_18),
    (19, _MIGRATION_19),
    (20, _MIGRATION_20),
    (21, _MIGRATION_21),
    (22, _MIGRATION_22),
    (23, _MIGRATION_23),
    (24, _MIGRATION_24),
    (25, _MIGRATION_25),
    (26, _MIGRATION_26),
    (27, _MIGRATION_27),
    (28, _MIGRATION_28),
    (29, _MIGRATION_29),
    (30, _MIGRATION_30),
    (31, _MIGRATION_31),
    (32, _MIGRATION_32),
    (33, _MIGRATION_33),
    (34, _MIGRATION_34),
    (35, _MIGRATION_35),
    (36, _MIGRATION_36),
    (37, _MIGRATION_37),
    (38, _MIGRATION_38),
    (39, _MIGRATION_39),
    (40, _MIGRATION_40),
    (41, _MIGRATION_41),
    (42, _MIGRATION_42),
    (43, _MIGRATION_43),
    (44, _MIGRATION_44),
    (45, _MIGRATION_45),
    (46, _MIGRATION_46),
    (47, _MIGRATION_47),
    (48, _MIGRATION_48),
    (49, _MIGRATION_49),
    (50, _MIGRATION_50),
    (51, _MIGRATION_51),
    (52, _MIGRATION_52),
    (53, _MIGRATION_53),
    (54, _MIGRATION_54),
    (55, _MIGRATION_55),
    (56, _MIGRATION_56),
    (57, _MIGRATION_57),
    (58, _MIGRATION_58),
    (59, _MIGRATION_59),
    (60, _MIGRATION_60),
    (61, _MIGRATION_61),
    (62, _MIGRATION_62),
    (63, _MIGRATION_63),
    (64, _MIGRATION_64),
    (65, _MIGRATION_65),
    (66, _MIGRATION_66),
    (67, _MIGRATION_67),
    (68, _MIGRATION_68),
    (69, _MIGRATION_69),
    (70, _MIGRATION_70),
    (71, _MIGRATION_71),
    (72, _MIGRATION_72),
    (73, _MIGRATION_73),
    (74, _MIGRATION_74),
    (75, _MIGRATION_75),
    (76, _MIGRATION_76),
    (77, _MIGRATION_77),
    (78, _MIGRATION_78),
    (79, _MIGRATION_79),
    (80, _MIGRATION_80),
    (81, _MIGRATION_81),
    (82, _MIGRATION_82),
    (83, _MIGRATION_83),
    (84, _MIGRATION_84),
    (85, _MIGRATION_85),
    (86, _MIGRATION_86),
    (87, _MIGRATION_87),
    (88, _MIGRATION_88),
    (89, _MIGRATION_89),
    (90, _MIGRATION_90),
    (91, _MIGRATION_91),
    (92, _MIGRATION_92),
    (93, _MIGRATION_93),
    (94, _MIGRATION_94),
    (95, _MIGRATION_95),
    (96, _MIGRATION_96),
    (97, _MIGRATION_97),
    (98, _MIGRATION_98),
    (99, _MIGRATION_99),
    (100, _MIGRATION_100),
    (101, _MIGRATION_101),
    (102, _MIGRATION_102),
    (103, _MIGRATION_103),
    (104, _MIGRATION_104),
    (105, _MIGRATION_105),
    (106, _MIGRATION_106),
    (107, _MIGRATION_107),
    (108, _MIGRATION_108),
    (109, _MIGRATION_109),
    (110, _MIGRATION_110),
    (111, _MIGRATION_111),
    (112, _MIGRATION_112),
    (113, _MIGRATION_113),
    (114, _MIGRATION_114),
    (115, _MIGRATION_115),
    (116, _MIGRATION_116),
    (117, _MIGRATION_117),
    (118, _MIGRATION_118),
    (119, _MIGRATION_119),
    (120, _MIGRATION_120),
)

SCHEMA_VERSION = MIGRATIONS[-1][0]

TABLES: tuple[str, ...] = (
    "stations",
    "sections",
    "locomotives",
    "vehicles",
    "formations",
    "formation_vehicles",
    "services",
    "people",
    "competencies",
    "route_knowledge",
    "unavailability",
    "roster_assignments",
    "fares",
    "bookings",
    "defects",
    "workshop_jobs",
    "fuel_stocks",
    "fuel_movements",
    "inspections",
    "inspection_findings",
    "possessions",
    "membership_types",
    "members",
    "member_payments",
    "donations",
    "customers",
    "invoices",
    "invoice_lines",
    "invoice_payments",
    "charters",
    "incidents",
    "incident_people",
    "incident_actions",
    "products",
    "product_movements",
    "sales",
    "sale_lines",
    "cash_ups",
    "weather_observations",
    "weather_restrictions",
    "group_bookings",
    "group_booking_lines",
    "event_trains",
    "event_bookings",
    "timetable_patterns",
    "pattern_exceptions",
    "pattern_generations",
    "service_actuals",
    "delay_events",
    "duty_shifts",
    "shift_signups",
    "pass_types",
    "travel_passes",
    "pass_uses",
    "pass_payments",
    "lost_items",
    "lost_enquiries",
    "lost_claims",
    "compensation_claims",
    "gift_vouchers",
    "voucher_redemptions",
    "fare_inspections",
    "penalty_notices",
    "station_access",
    "assistance_requests",
    "cycle_reservations",
    "catering_orders",
    "catering_lines",
    "feedback_cases",
    "training_courses",
    "training_sessions",
    "training_enrolments",
    "expense_claims",
    "safety_briefings",
    "photo_permits",
    "permit_sections",
    "seat_reservations",
    "parcels",
    "parcel_events",
    "operating_notices",
    "notice_acknowledgements",
    "block_movements",
    "crossings",
    "crossing_faults",
    "crossing_inspections",
    "appeals",
    "appeal_pledges",
    "steamings",
    "boiler_washouts",
    "ftr_exams",
    "ftr_items",
    "overhaul_projects",
    "overhaul_milestones",
    "overhaul_costs",
    "locomotive_hires",
    "insurance_policies",
    "insurance_claims",
    "station_units",
    "tenancies",
    "tenancy_rent_periods",
    "medical_exams",
    "medical_restrictions",
    "artefacts",
    "artefact_loans",
    "artefact_checks",
    "car_parks",
    "parking_permits",
    "parking_stays",
    "disruptions",
    "disruption_services",
    "disruption_announcements",
    "connection_protections",
    "operating_days",
    "readiness_checks",
    "day_closes",
    "close_lines",
    "safety_audits",
    "audit_findings",
    "controlled_documents",
    "document_audiences",
    "document_versions",
    "document_acknowledgements",
    "grant_awards",
    "grant_claims",
    "grant_costs",
    "budgets",
    "budget_lines",
    "budget_entries",
    "budget_revisions",
    "gift_aid_declarations",
    "gift_aid_claims",
    "gift_aid_claim_lines",
    "ppe_items",
    "ppe_stock",
    "ppe_movements",
    "ppe_issues",
    "ppe_inspections",
    "locks",
    "keys",
    "key_issues",
    "key_verifications",
    "rekey_events",
    "sidings",
    "siding_inspections",
    "siding_blocks",
    "siding_placements",
    "shunt_moves",
    "water_columns",
    "water_samples",
    "water_tank_movements",
    "chemical_deliveries",
    "chemical_wastage",
    "water_fills",
    "water_column_events",
    "cleaning_jobs",
    "cleaning_tasks",
    "structures",
    "structure_exams",
    "structure_defects",
    "structure_works",
    "vegetation_zones",
    "vegetation_surveys",
    "vegetation_works",
    "signal_assets",
    "signal_tests",
    "signal_faults",
    "slopes",
    "slope_inspections",
    "slope_defects",
    "slope_works",
    "boundary_runs",
    "boundary_inspections",
    "boundary_breaches",
    "boundary_renewals",
    "track_lengths",
    "track_inspections",
    "track_defects",
    "track_works",
    "fire_equipment",
    "fire_checks",
    "fire_discharges",
    "fire_defects",
    "fire_drills",
    "waste_streams",
    "waste_carriers",
    "waste_deposits",
    "waste_collections",
    "radio_sets",
    "radio_checks",
    "radio_faults",
    "radio_issues",
    "radio_coverage",
    "turntables",
    "turntable_inspections",
    "turntable_defects",
    "turntable_lockouts",
    "turntable_movements",
    "lifting_equipment",
    "lifting_exams",
    "lifting_defects",
    "lifting_lifts",
    "lamps",
    "lamp_services",
    "lamp_defects",
    "lamp_issues",
    "lamp_fuel_ledger",
    "film_shoots",
    "film_locations",
    "film_requirements",
    "film_recces",
    "film_payments",
    "education_programmes",
    "education_visits",
    "education_payments",
    "education_sessions",
    "education_feedback",
    "energy_meters",
    "energy_readings",
    "energy_bills",
    "energy_arrays",
    "energy_generation",
    "energy_carbon_factors",
    "energy_projects",
    "ecology_sites",
    "ecology_records",
    "ecology_licences",
    "ecology_mitigations",
    "ecology_surveys",
    "ecology_invasive_stands",
    "ecology_invasive_treatments",
    "ecology_invasive_checks",
    "archives_locations",
    "archives_items",
    "archives_treatments",
    "archives_treatment_costs",
    "archives_loans",
    "archives_loan_lines",
    "archives_digitisation_jobs",
    "archives_readings",
    "archives_deaccessions",
    "feeders_routes",
    "feeders_stops",
    "feeders_buses",
    "feeders_drivers",
    "feeders_trips",
    "feeders_bookings",
    "legacies_pledges",
    "legacies_estates",
    "legacies_receipts",
    "legacies_costs",
    "legacies_allocations",
    "legacies_spends",
    "legacies_recognitions",
    "legacies_writeoffs",
    "sponsorships_assets",
    "sponsorships_sponsors",
    "sponsorships_agreements",
    "sponsorships_instalments",
    "sponsorships_payments",
    "sponsorships_plaques",
    "sponsorships_benefit_uses",
    "auctions_sales",
    "auctions_bidders",
    "auctions_lots",
    "auctions_bids",
    "auctions_payments",
    "auctions_payouts",
    "camping_coaches",
    "camping_bookings",
    "camping_payments",
    "camping_turnarounds",
    "camping_closures",
    "asbestos_surveys",
    "asbestos_materials",
    "asbestos_samples",
    "asbestos_actions",
    "asbestos_reinspections",
    "asbestos_removals",
    "apprentices_programmes",
    "apprentices_apprentices",
    "apprentices_breaks",
    "apprentices_rotations",
    "apprentices_reviews",
    "apprentices_otj",
    "apprentices_funding",
    "apprentices_assessments",
    "drainage_assets",
    "drainage_inspections",
    "drainage_jobs",
    "drainage_floods",
    "safeguarding_checks",
    "safeguarding_training",
    "safeguarding_assignments",
    "safeguarding_concerns",
    "firstaid_units",
    "firstaid_checks",
    "firstaid_uses",
    "firstaid_qualifications",
    "paint_liveries",
    "paint_batches",
    "paint_booths",
    "paint_jobs",
    "paint_job_stages",
    "paint_booth_bookings",
    "paint_batch_uses",
    "bothy_rooms",
    "bothy_beds",
    "bothy_bookings",
    "bothy_cleanings",
    "footplate_sessions",
    "footplate_payments",
    "wire_circuits",
    "wire_tests",
    "wire_faults",
    "drone_pilots",
    "drone_flights",
    "guided_tours",
    "tour_bookings",
    "tour_payments",
    "uniform_garments",
    "uniform_issues",
    "uniform_payments",
    "uniform_laundry",
    "patrol_routes",
    "patrols",
    "patrol_findings",
    "patrol_actions",
    "visiting_locomotives",
    "visiting_movements",
    "visiting_clearances",
    "visiting_running_days",
    "visiting_damage",
    "visiting_payments",
    "galas",
    "gala_locomotives",
    "gala_slots",
    "gala_products",
    "gala_sales",
    "gala_shifts",
    "rescues",
    "rescue_authorities",
    "rescue_timeline",
    "rescue_detrainments",
    "rescue_welfare_checks",
    "rescue_transport",
    "rescue_cancellations",
    "rescue_costs",
    "adhesion_reports",
    "adhesion_restrictions",
    "adhesion_treatments",
    "adhesion_sander_checks",
    "adhesion_delays",
    "washout_jobs",
    "washout_stages",
    "washout_findings",
    "washout_water_tests",
    "washout_costs",
    "gauging_profiles",
    "gauging_profile_points",
    "gauging_clearances",
    "gauging_clearance_points",
    "gauging_assessments",
    "gauging_assessment_lines",
    "gauging_runs",
    "gauging_run_stages",
    "gauging_run_findings",
    "gauging_run_costs",
    "gauging_restrictions",
    "recorder_units",
    "recorder_downloads",
    "recorder_events",
    "recorder_calibrations",
    "recorder_log",
    "detonator_stores",
    "detonator_batches",
    "detonator_issues",
    "detonator_uses",
    "detonator_quarantines",
    "detonator_disposals",
    "detonator_inspections",
    "detonator_stocktake_lines",
    "detonator_movements",
    "ballast_sources",
    "ballast_stockpiles",
    "ballast_deliveries",
    "ballast_sleeper_batches",
    "ballast_jobs",
    "ballast_movements",
    "ballast_sleeper_movements",
    "ballast_profiles",
    "ballast_profile_readings",
    "ballast_tamping_passes",
    "ballast_settlement_readings",
    "ballast_excavations",
    "ballast_spoil_loads",
    "ballast_stocktakes",
    "ballast_job_costs",
    "wheelset_units",
    "wheelset_assignments",
    "wheelset_measurements",
    "wheelset_restrictions",
    "wheelset_turnings",
    "wheelset_axle_tests",
    "wheelset_bearing_exams",
    "wheelset_swaps",
    "wheelset_mileage_entries",
    "wheelset_costs",
    "wheelset_condemnations",
    "winter_plans",
    "winter_plan_items",
    "winter_ploughs",
    "winter_plough_exams",
    "winter_heaters",
    "winter_heater_tests",
    "winter_heater_faults",
    "winter_water_points",
    "winter_freeze_events",
    "winter_deicer_stores",
    "winter_forecasts",
    "winter_standby",
    "winter_standby_crew",
    "winter_snow_readings",
    "winter_clearance_runs",
    "winter_deicer_movements",
    "winter_ice_inspections",
    "winter_suspensions",
    "winter_reviews",
    "winter_review_actions",
    "fleet_forecasts",
    "fleet_forecast_lines",
    "recruitment_campaigns",
    "recruitment_applicants",
    "recruitment_events",
    "retention_awards",
    "retention_checkins",
    "lifecycle_funds",
    "lifecycle_movements",
    "fare_reviews",
    "fare_review_lines",
    "risk_hazards",
    "risk_controls",
    "risk_reviews",
    "succession_plans",
    "adoption_groups",
    "adoption_tasks",
    "adoption_inspections",
    "actors",
    "actor_events",
    "brake_tests",
    "brake_test_vehicles",
    "brake_restrictions",
    "rule_amendments",
    "rule_amendment_roles",
    "rule_acknowledgements",
    "ticket_stock_books",
    "ticket_stock_movements",
    "ticket_stock_counts",
    "boiler_water_samples",
    "boiler_water_actions",
    "boiler_water_treatments",
    "trespass_incidents",
    "trespass_actions",
    "actor_policy",
    "audit_log",
)
