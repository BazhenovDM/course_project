CREATE TYPE order_state AS ENUM (
    'awaiting_hold', 'ready_to_pay', 'awaiting_payment', 'paid',
    'awaiting_issue', 'ticketed', 'hold_rejected', 'review'
);
CREATE TYPE operation_state AS ENUM ('pending', 'unknown', 'declined', 'confirmed');
CREATE TYPE operation_kind AS ENUM ('hold', 'issue');
CREATE TYPE case_reason AS ENUM (
    'hold_unknown', 'payment_unknown', 'issue_unknown', 'issue_declined', 'paid_hold_expired'
);
CREATE TYPE case_state AS ENUM ('open', 'resolved');

CREATE TABLE airports (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    iata text NOT NULL UNIQUE CHECK (iata ~ '^[A-Z]{3}$'),
    name text NOT NULL CHECK (btrim(name) <> ''),
    city text NOT NULL CHECK (btrim(city) <> ''),
    time_zone text NOT NULL
);

CREATE TABLE airlines (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    code text NOT NULL UNIQUE CHECK (code ~ '^[A-Z0-9]{2,3}$'),
    name text NOT NULL CHECK (btrim(name) <> '')
);

CREATE TABLE flights (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    airline_id bigint NOT NULL REFERENCES airlines ON DELETE RESTRICT,
    flight_number text NOT NULL CHECK (btrim(flight_number) <> ''),
    origin_airport_id bigint NOT NULL REFERENCES airports ON DELETE RESTRICT,
    destination_airport_id bigint NOT NULL REFERENCES airports ON DELETE RESTRICT,
    departure_at timestamptz NOT NULL CHECK (isfinite(departure_at)),
    arrival_at timestamptz NOT NULL CHECK (isfinite(arrival_at)),
    UNIQUE (airline_id, flight_number, departure_at),
    CHECK (origin_airport_id <> destination_airport_id),
    CHECK (arrival_at > departure_at)
);

CREATE TABLE flight_offers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    flight_id bigint NOT NULL REFERENCES flights ON DELETE RESTRICT,
    fare_code text NOT NULL CHECK (btrim(fare_code) <> ''),
    price numeric(12,2) NOT NULL CHECK (price > 0 AND price < 'Infinity'::numeric),
    currency text NOT NULL DEFAULT 'RUB' CHECK (currency = 'RUB'),
    fare_terms text NOT NULL CHECK (btrim(fare_terms) <> ''),
    version bigint NOT NULL DEFAULT 1 CHECK (version > 0),
    UNIQUE (flight_id, fare_code)
);

CREATE TABLE customers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL CHECK (btrim(name) <> ''),
    email text NOT NULL UNIQUE CHECK (email = lower(btrim(email)) AND email ~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$')
);

CREATE TABLE passengers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES customers ON DELETE RESTRICT,
    name text NOT NULL CHECK (btrim(name) <> ''),
    birth_date date NOT NULL CHECK (isfinite(birth_date)),
    UNIQUE (customer_id, id)
);

CREATE TABLE orders (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES customers ON DELETE RESTRICT,
    passenger_id bigint NOT NULL,
    state order_state NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (customer_id, passenger_id) REFERENCES passengers (customer_id, id) ON DELETE RESTRICT
);

CREATE TABLE order_terms (
    order_id bigint PRIMARY KEY REFERENCES orders ON DELETE RESTRICT,
    offer_id bigint NOT NULL REFERENCES flight_offers ON DELETE RESTRICT,
    offer_version bigint NOT NULL CHECK (offer_version > 0),
    price numeric(12,2) NOT NULL CHECK (price > 0 AND price < 'Infinity'::numeric),
    currency text NOT NULL CHECK (currency = 'RUB'),
    fare_terms text NOT NULL CHECK (btrim(fare_terms) <> ''),
    accepted_at timestamptz NOT NULL
);

CREATE TABLE supplier_operations (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id bigint NOT NULL REFERENCES orders ON DELETE RESTRICT,
    kind operation_kind NOT NULL,
    state operation_state NOT NULL DEFAULT 'pending',
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    result_at timestamptz,
    confirmation_ref text CHECK (btrim(confirmation_ref) <> ''),
    decline_reason text CHECK (btrim(decline_reason) <> ''),
    UNIQUE (order_id, kind),
    UNIQUE (order_id, id),
    CHECK ((state IN ('confirmed', 'declined')) = (result_at IS NOT NULL)),
    CHECK ((state = 'confirmed') = (confirmation_ref IS NOT NULL)),
    CHECK ((state = 'declined') = (decline_reason IS NOT NULL)),
    CHECK (result_at >= registered_at)
);

CREATE TABLE holds (
    order_id bigint PRIMARY KEY REFERENCES orders ON DELETE RESTRICT,
    operation_id bigint NOT NULL UNIQUE,
    hold_number text NOT NULL UNIQUE CHECK (btrim(hold_number) <> ''),
    confirmed_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (isfinite(expires_at)),
    FOREIGN KEY (order_id, operation_id) REFERENCES supplier_operations (order_id, id) ON DELETE RESTRICT,
    CHECK (expires_at > confirmed_at)
);

CREATE TABLE payment_attempts (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id bigint NOT NULL REFERENCES orders ON DELETE RESTRICT,
    request_key uuid NOT NULL,
    provider_payment_id text NOT NULL UNIQUE CHECK (btrim(provider_payment_id) <> ''),
    state operation_state NOT NULL DEFAULT 'pending',
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    result_at timestamptz,
    amount numeric(12,2) NOT NULL CHECK (amount > 0 AND amount < 'Infinity'::numeric),
    currency text NOT NULL CHECK (currency = 'RUB'),
    UNIQUE (order_id, request_key),
    UNIQUE (order_id, id),
    CHECK ((state IN ('declined', 'confirmed')) = (result_at IS NOT NULL)),
    CHECK (result_at >= registered_at)
);

CREATE UNIQUE INDEX one_live_payment_per_order ON payment_attempts (order_id)
    WHERE state IN ('pending', 'unknown', 'confirmed');

CREATE TABLE tickets (
    order_id bigint PRIMARY KEY REFERENCES orders ON DELETE RESTRICT,
    operation_id bigint NOT NULL UNIQUE,
    ticket_number text NOT NULL UNIQUE CHECK (btrim(ticket_number) <> ''),
    registered_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (order_id, operation_id) REFERENCES supplier_operations (order_id, id) ON DELETE RESTRICT
);

CREATE TABLE support_cases (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id bigint NOT NULL REFERENCES orders ON DELETE RESTRICT,
    reason case_reason NOT NULL,
    supplier_operation_id bigint,
    payment_attempt_id bigint,
    state case_state NOT NULL DEFAULT 'open',
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    resolved_at timestamptz,
    resolution text CHECK (btrim(resolution) <> ''),
    UNIQUE (order_id, id),
    FOREIGN KEY (order_id, supplier_operation_id) REFERENCES supplier_operations (order_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (order_id, payment_attempt_id) REFERENCES payment_attempts (order_id, id) ON DELETE RESTRICT,
    CHECK ((reason IN ('hold_unknown', 'issue_unknown', 'issue_declined')) = (supplier_operation_id IS NOT NULL)),
    CHECK ((reason = 'payment_unknown') = (payment_attempt_id IS NOT NULL)),
    CHECK ((state = 'resolved') = (resolved_at IS NOT NULL)),
    CHECK ((state = 'resolved') = (resolution IS NOT NULL)),
    CHECK (resolved_at >= opened_at)
);

CREATE UNIQUE INDEX one_open_case_per_order ON support_cases (order_id) WHERE state = 'open';

CREATE TABLE order_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id bigint NOT NULL REFERENCES orders ON DELETE RESTRICT,
    code text NOT NULL CHECK (btrim(code) <> ''),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    supplier_operation_id bigint,
    payment_attempt_id bigint,
    support_case_id bigint,
    basis text NOT NULL CHECK (btrim(basis) <> ''),
    FOREIGN KEY (order_id, supplier_operation_id) REFERENCES supplier_operations (order_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (order_id, payment_attempt_id) REFERENCES payment_attempts (order_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (order_id, support_case_id) REFERENCES support_cases (order_id, id) ON DELETE RESTRICT
);

CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    entity text NOT NULL CHECK (entity IN ('orders', 'payment_attempts')),
    entity_id bigint NOT NULL,
    operation text NOT NULL CHECK (operation IN ('INSERT', 'UPDATE', 'DELETE')),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    previous_values jsonb,
    new_values jsonb,
    CHECK ((operation <> 'INSERT') = (previous_values IS NOT NULL)),
    CHECK ((operation <> 'DELETE') = (new_values IS NOT NULL))
);

CREATE INDEX orders_by_passenger ON orders (passenger_id);
CREATE INDEX order_terms_by_offer ON order_terms (offer_id);
CREATE INDEX order_events_by_order ON order_events (order_id, occurred_at, id);
